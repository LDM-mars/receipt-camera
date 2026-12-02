// 영수증 사진기 화면: 카메라 미리보기 → 카운트다운(컷 수만큼) → 촬영 → 영수증 표시 → 출력
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const app = $("app");
  const video = $("video");
  const previewMsg = $("previewMsg");
  const countdownEl = $("countdown");
  const progressEl = $("shotProgress");
  const slot = $("slot");
  const receiptImg = $("receipt");
  const resultMsg = $("resultMsg");
  const errorMsg = $("errorMsg");
  const flashEl = $("flash");
  const badgesEl = $("badges");
  const winnerEl = $("winner");

  let screen = { title: "", ratio: [4, 3], mirror: true, countdown: 3, result_seconds: 10,
    camera_name: "", keep_awake: true, layout: "1", shots: 1 };
  let screenJSON = "";
  let screenLoaded = false;
  let state = "idle";
  let session = 0;          // 촬영할 때마다 늘어남. 이전 촬영의 늦은 응답이 화면을 바꾸지 않게 함
  let backTimer = null;
  let winnerTimer = null;

  let stream = null;
  let cameraStarting = false;
  let cameraProblem = "";
  let cameraAutoRetry = true;
  let wakeLock = null;

  let printerBadge = null;
  let serverDown = false;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const adminOpen = () => !!(window.BoothAdmin && window.BoothAdmin.isOpen());

  function setState(s) {
    state = s;
    app.dataset.state = s;
  }

  function restartAnimation(el, cls) {
    el.classList.remove(cls);
    void el.offsetWidth;
    el.classList.add(cls);
  }

  function blobToBase64(blob) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result));
      r.onerror = () => reject(new Error("사진을 읽지 못했어요"));
      r.readAsDataURL(blob);
    });
  }

  // ---------- 서버 ----------

  async function api(path, options) {
    const res = await fetch(path, options);
    let data = {};
    try { data = await res.json(); } catch (_) { /* 본문 없음 */ }
    if (!res.ok) throw new Error(data.error || `요청 실패 (${res.status})`);
    return data;
  }

  function post(path, body) {
    return api(path, { method: "POST", headers: { "X-Booth": "1", "Content-Type": "application/json" },
      body: JSON.stringify(body) });
  }

  function applyScreen(s) {
    const json = JSON.stringify(s);
    if (json === screenJSON) return;
    const cameraChanged = screenLoaded && s.camera_name !== screen.camera_name;
    screenJSON = json;
    screen = Object.assign({}, screen, s);
    const [w, h] = screen.ratio;
    document.documentElement.style.setProperty("--ratio", `${w} / ${h}`);
    document.documentElement.style.setProperty("--ratio-num", String(w / h));
    video.classList.toggle("mirror", !!screen.mirror);
    $("title").textContent = screen.title || "";
    const shots = screen.shots > 1 ? `${screen.shots}장을 ` : "";
    $("hint").textContent = screen.countdown > 0
      ? `버튼을 누르면 ${screen.countdown}초 뒤에 ${shots}찍어요`
      : `버튼을 누르면 바로 ${shots}찍어요`;
    updateWakeLock();
    if (cameraChanged) {
      stopCamera();
      startCamera();
    }
  }

  async function refreshStatus() {
    try {
      const st = await api("/api/status");
      serverDown = false;
      applyScreen(st.screen);
      if (!screenLoaded) {
        screenLoaded = true;
        startCamera();
      }
      const p = st.printer;
      if (!p.ok) printerBadge = { level: "error", text: p.message };
      else if (st.last_error) printerBadge = { level: "error", text: st.last_error };
      else if (p.kind === "preview") printerBadge = { level: "info", text: "미리보기 모드 (프린터 없음)", title: p.message };
      else printerBadge = null;
    } catch (_) {
      serverDown = true;
    }
    renderBadges();
  }

  function renderBadges() {
    const items = [];
    if (serverDown) items.push({ level: "error", text: "서버 꺼짐: 실행 창을 확인하세요" });
    if (cameraProblem) items.push({ level: "error", text: cameraProblem });
    if (printerBadge) items.push(printerBadge);
    badgesEl.replaceChildren(...items.map((it) => {
      const el = document.createElement("div");
      el.className = `badge ${it.level}`;
      el.textContent = it.text;
      if (it.title) el.title = it.title;
      return el;
    }));
  }

  // ---------- 화면 항상 켜짐 ----------

  async function updateWakeLock() {
    const want = screen.keep_awake && "wakeLock" in navigator && document.visibilityState === "visible";
    if (want && !wakeLock) {
      try {
        wakeLock = await navigator.wakeLock.request("screen");
        wakeLock.addEventListener("release", () => { wakeLock = null; });
      } catch (_) { /* 지원하지 않거나 거부됨 */ }
    } else if (!want && wakeLock) {
      wakeLock.release().catch(() => {});
      wakeLock = null;
    }
  }
  document.addEventListener("visibilitychange", updateWakeLock);

  // ---------- 카메라 ----------

  function setCameraProblem(msg) {
    cameraProblem = msg || "";
    app.classList.toggle("cam-ok", !msg);
    if (msg) previewMsg.textContent = msg;
    renderBadges();
  }

  function constraints(deviceId) {
    const v = { width: { ideal: 1920 }, height: { ideal: 1080 } };
    if (deviceId) v.deviceId = { exact: deviceId };
    else v.facingMode = { ideal: "user" };  // 태블릿은 앞 카메라 (웹캠만 있는 노트북은 상관없음)
    return { audio: false, video: v };
  }

  // 가상 카메라·적외선(얼굴 인식) 카메라는 화면이 까맣게 나와서 자동 선택에서 뺌
  const NOT_REAL_CAMERA = /virtual|\bir\b|infrared|snap camera|xsplit|manycam|nvidia broadcast|mirametrix/i;

  function pickCamera(cams, name, currentId) {
    if (name) {
      // 설정에서 고른 이름이 있으면 그 카메라 (이 PC에 없으면 아래 자동 선택)
      const want = name.toLowerCase();
      const byName = cams.find((d) => d.label.toLowerCase().includes(want));
      if (byName) return byName;
    }
    const current = cams.find((d) => d.deviceId === currentId);
    if (current && !NOT_REAL_CAMERA.test(current.label)) return current;
    return cams.find((d) => d.label && !NOT_REAL_CAMERA.test(d.label)) || current;
  }

  function stopCamera() {
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null;
    video.srcObject = null;
  }

  async function startCamera() {
    if (stream || cameraStarting) return;
    const md = navigator.mediaDevices;
    if (!md || !md.getUserMedia) {
      cameraAutoRetry = false;
      setCameraProblem("이 브라우저에서는 카메라를 쓸 수 없어요");
      return;
    }
    cameraStarting = true;
    try {
      let s = await md.getUserMedia(constraints());
      // 카메라 이름은 권한을 받은 뒤에만 보여서, 일단 켠 다음 맞는 카메라로 바꿈
      const cams = (await md.enumerateDevices()).filter((d) => d.kind === "videoinput");
      const current = s.getVideoTracks()[0].getSettings().deviceId;
      const found = pickCamera(cams, screen.camera_name, current);
      if (found && found.deviceId !== current) {
        try {
          const s2 = await md.getUserMedia(constraints(found.deviceId));
          s.getTracks().forEach((t) => t.stop());
          s = s2;
        } catch (e) {
          // 고른 카메라가 안 켜지면 처음 켠 카메라를 그대로 씀
        }
      }
      stream = s;
      video.srcObject = s;
      video.play().catch(() => {});  // 아이패드 사파리는 autoplay만으로 안 켜질 때가 있음
      s.getVideoTracks()[0].addEventListener("ended", () => {
        stopCamera();
        setCameraProblem("카메라 연결이 끊겼어요");
      });
      cameraAutoRetry = true;
      setCameraProblem("");
    } catch (e) {
      const name = e && e.name;
      cameraAutoRetry = name !== "NotAllowedError";
      setCameraProblem(
        name === "NotAllowedError" ? "카메라 권한이 필요해요 (주소창 옆에서 허용한 뒤 화면을 누르세요)"
          : name === "NotFoundError" || name === "OverconstrainedError" ? "카메라가 없어요"
            : name === "NotReadableError" ? "다른 프로그램이 카메라를 쓰고 있어요"
              : "카메라를 켜지 못했어요"
      );
    } finally {
      cameraStarting = false;
    }
  }

  function capture() {
    const c = document.createElement("canvas");
    c.width = video.videoWidth;
    c.height = video.videoHeight;
    c.getContext("2d").drawImage(video, 0, 0);
    // 자르기와 좌우 반전은 서버가 함 (미리보기와 같은 방식)
    return new Promise((resolve, reject) => {
      c.toBlob((b) => (b ? resolve(b) : reject(new Error("사진을 만들지 못했어요"))), "image/jpeg", 0.92);
    });
  }

  // ---------- 당첨 축하 ----------

  function showWinner(title, message, slipUrl) {
    $("winnerTitle").textContent = title;
    $("winnerMsg").textContent = message;
    const slipImg = $("winnerSlip");
    if (slipUrl) slipImg.src = slipUrl;
    else slipImg.removeAttribute("src");
    const confetti = $("confetti");
    const colors = ["#ff4b3a", "#ffd23f", "#3bceac", "#5b8cff", "#ff8fd6", "#ffffff"];
    confetti.replaceChildren(...Array.from({ length: 70 }, (_, i) => {
      const p = document.createElement("i");
      p.style.left = `${Math.random() * 100}%`;
      p.style.background = colors[i % colors.length];
      p.style.animationDelay = `${Math.random() * 1.2}s`;
      p.style.animationDuration = `${2.4 + Math.random() * 1.8}s`;
      p.style.transform = `rotate(${Math.random() * 360}deg)`;
      return p;
    }));
    winnerEl.hidden = false;
    clearTimeout(winnerTimer);
    winnerTimer = setTimeout(hideWinner, 6000);
  }

  function hideWinner() {
    clearTimeout(winnerTimer);
    winnerEl.hidden = true;
    $("confetti").replaceChildren();
  }
  winnerEl.addEventListener("click", hideWinner);

  // ---------- 촬영 흐름 ----------

  function backToIdle() {
    clearTimeout(backTimer);
    hideWinner();
    setState("idle");
    slot.classList.remove("drop");
    receiptImg.removeAttribute("src");
    resultMsg.textContent = "";
  }

  function showError(msg, my) {
    if (my !== session) return;
    progressEl.textContent = "";
    errorMsg.textContent = msg;
    setState("error");
    clearTimeout(backTimer);
    backTimer = setTimeout(backToIdle, 4000);
  }

  function onShutter() {
    if (adminOpen()) return;
    if (!stream && !cameraAutoRetry) startCamera();  // 권한을 허용한 뒤 화면을 누르면 다시 시도
    if (state === "idle" || state === "result" || state === "error") shoot();
  }

  async function shoot() {
    if (!stream || !video.videoWidth) {
      startCamera();
      return;
    }
    const my = ++session;
    const total = Math.max(1, screen.shots || 1);
    clearTimeout(backTimer);
    hideWinner();
    slot.classList.remove("drop");
    setState("countdown");

    const blobs = [];
    for (let i = 0; i < total; i++) {
      progressEl.textContent = total > 1 ? `${i + 1} / ${total}` : "";
      for (let n = screen.countdown; n > 0; n--) {
        countdownEl.textContent = String(n);
        restartAnimation(countdownEl, "tick");
        await sleep(1000);
        if (my !== session) return;
      }
      countdownEl.textContent = "";
      countdownEl.classList.remove("tick");
      try {
        blobs.push(await capture());
      } catch (e) {
        return showError(e.message, my);
      }
      restartAnimation(flashEl, "on");
      if (i < total - 1) {
        await sleep(800);  // 다음 컷 전에 자세를 바꿀 시간
        if (my !== session) return;
      }
    }
    progressEl.textContent = "";
    setState("processing");

    let shot;
    try {
      const images = await Promise.all(blobs.map(blobToBase64));
      shot = await post("/api/shoot", { images });
    } catch (e) {
      if (/사진 수가/.test(e.message)) refreshStatus();  // 도중에 설정이 바뀐 경우
      return showError(`${e.message}. 다시 눌러 주세요`, my);
    }
    if (my !== session) return;

    receiptImg.onload = () => restartAnimation(slot, "drop");
    receiptImg.src = shot.receipt;
    resultMsg.textContent = "출력 중…";
    setState("result");
    if (shot.winner) showWinner(shot.winner_title, shot.winner_message, shot.winner_slip);

    try {
      const r = await post("/api/print", { id: shot.id });
      if (my !== session) return;
      resultMsg.textContent = !r.printed ? "미리보기 모드: 출력은 하지 않았어요"
        : r.winner_slip ? "사진과 당첨 영수증을 가져가세요!" : "사진을 가져가세요!";
    } catch (e) {
      if (my !== session) return;
      resultMsg.textContent = `출력하지 못했어요: ${e.message}`;
      refreshStatus();
    }
    backTimer = setTimeout(() => { if (my === session) backToIdle(); }, screen.result_seconds * 1000);
  }

  // ---------- 설정 화면 들어가기 (오른쪽 위 구석 1초 또는 F2) ----------
  const ADMIN_HOLD_MS = 1000;  // admin.css의 hold 애니메이션 시간과 맞춤

  function openAdmin() {
    if (state === "countdown" || state === "processing" || !window.BoothAdmin) return;
    window.BoothAdmin.open();
  }

  const hotspot = $("adminHotspot");
  let pressTimer = null;
  hotspot.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    e.stopPropagation();
    hotspot.classList.add("pressing");
    pressTimer = setTimeout(() => {
      hotspot.classList.remove("pressing");
      openAdmin();
    }, ADMIN_HOLD_MS);
  });
  for (const ev of ["pointerup", "pointerleave", "pointercancel"]) {
    hotspot.addEventListener(ev, () => {
      clearTimeout(pressTimer);
      hotspot.classList.remove("pressing");
    });
  }
  hotspot.addEventListener("click", (e) => e.stopPropagation());

  // ---------- 입력 ----------

  $("shutter").addEventListener("click", onShutter);
  $("again").addEventListener("click", onShutter);
  $("preview").addEventListener("click", onShutter);
  document.addEventListener("keydown", (e) => {
    if (e.key === "F2") {
      e.preventDefault();
      if (!adminOpen()) openAdmin();
      return;
    }
    if (adminOpen()) return;
    if (e.code === "Space" || e.code === "Enter" || e.code === "NumpadEnter") {
      e.preventDefault();
      if (!e.repeat) onShutter();
    }
  });
  document.addEventListener("contextmenu", (e) => e.preventDefault());

  // 마우스를 3초 동안 안 움직이면 커서를 숨김
  let cursorTimer = null;
  document.addEventListener("mousemove", () => {
    document.body.classList.remove("hide-cursor");
    clearTimeout(cursorTimer);
    cursorTimer = setTimeout(() => { if (!adminOpen()) document.body.classList.add("hide-cursor"); }, 3000);
  });

  // 설정 화면에서 쓰는 기능
  window.Booth = {
    captureFrame: async () => (stream && video.videoWidth ? capture() : null),
    blobToBase64,
    refresh: refreshStatus,
  };
  window.addEventListener("booth:settings-saved", refreshStatus);

  // ---------- 시작 ----------

  if (navigator.mediaDevices && navigator.mediaDevices.addEventListener) {
    navigator.mediaDevices.addEventListener("devicechange", () => { if (!stream) startCamera(); });
  }
  setInterval(() => { if (!stream && cameraAutoRetry && screenLoaded) startCamera(); }, 2000);
  setInterval(refreshStatus, 5000);
  refreshStatus();
})();

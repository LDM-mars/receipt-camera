// 설정 화면: 비밀번호 → 탭별 설정 → 영수증 미리보기 → 저장 (config.json에 바로 적용)
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const pinEl = $("pin");
  const adminEl = $("admin");

  const TABS = [
    ["shoot", "촬영"],
    ["receipt", "영수증"],
    ["quality", "화질"],
    ["printer", "프린터"],
    ["stats", "기록·이벤트"],
    ["pin", "비밀번호"],
  ];
  const DATE_FORMATS = ["%Y.%m.%d %H:%M", "%Y.%m.%d", "%Y년 %m월 %d일", "%Y년 %m월 %d일 %H:%M", "%m/%d %H:%M"];
  const IDLE_CLOSE_MS = 5 * 60 * 1000;  // 5분 동안 아무것도 안 누르면 저장하지 않고 닫음

  let token = null;
  let info = null;         // 서버의 설정 정보 (settings, layouts, printers, printer, assets)
  let draft = null;        // 화면에서 고치는 설정
  let savedJSON = "";      // 마지막으로 저장된 설정 (바뀐 게 있는지 비교용)
  let tab = "shoot";
  let stats = null;
  let previewImage = null; // 미리보기에 쓸 카메라 사진 (base64)
  let previewTimer = null;
  let previewSeq = 0;
  let previewURL = null;
  let idleTimer = null;
  let pinValue = "";
  let busy = false;

  const clone = (o) => JSON.parse(JSON.stringify(o));
  const isDirty = () => draft && JSON.stringify(draft) !== savedJSON;

  // ---------- 서버 ----------

  async function call(method, path, body, binary) {
    const headers = { "X-Booth": "1" };
    if (token) headers["X-Admin-Token"] = token;
    let payload;
    if (body instanceof Blob) {
      headers["Content-Type"] = body.type || "application/octet-stream";
      payload = body;
    } else if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      payload = JSON.stringify(body);
    }
    const res = await fetch(path, { method, headers, body: payload });
    if (binary && res.ok) return res.blob();
    let data = {};
    try { data = await res.json(); } catch (_) { /* 본문 없음 */ }
    if (res.status === 401 && path !== "/api/admin/login") {
      closeAdmin(true);
      showPin("비밀번호를 다시 입력해 주세요");
    }
    if (!res.ok) throw new Error(data.error || `요청 실패 (${res.status})`);
    return data;
  }

  // ---------- 비밀번호 ----------

  function renderPin() {
    [...$("pinDots").children].forEach((d, i) => d.classList.toggle("on", i < pinValue.length));
  }

  function showPin(msg) {
    pinValue = "";
    renderPin();
    $("pinMsg").textContent = msg || "";
    pinEl.hidden = false;
  }

  function hidePin() {
    pinEl.hidden = true;
    pinValue = "";
  }

  async function pinKey(key) {
    if (busy) return;
    if (key === "close") return hidePin();
    if (key === "back") pinValue = pinValue.slice(0, -1);
    else if (/^\d$/.test(key) && pinValue.length < 4) pinValue += key;
    renderPin();
    if (pinValue.length < 4) return;
    busy = true;
    try {
      const res = await call("POST", "/api/admin/login", { pin: pinValue });
      token = res.token;
      hidePin();
      await openPanel();
    } catch (e) {
      $("pinMsg").textContent = e.message;
      const box = pinEl.querySelector(".pin-box");
      box.classList.remove("shake");
      void box.offsetWidth;
      box.classList.add("shake");
      pinValue = "";
      renderPin();
    } finally {
      busy = false;
    }
  }

  $("pinKeys").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-key]");
    if (b) pinKey(b.dataset.key);
  });

  // ---------- 화면 열기·닫기 ----------

  async function openPanel() {
    info = await call("GET", "/api/admin/settings");
    draft = clone(info.settings);
    savedJSON = JSON.stringify(draft);
    tab = "shoot";
    stats = null;
    buildShell();
    adminEl.hidden = false;
    document.body.classList.remove("hide-cursor");
    renderTab();
    await retakePreviewPhoto();
    touch();
  }

  function closeAdmin(force) {
    if (!force && isDirty() && !window.confirm("저장하지 않은 변경이 있어요. 저장하지 않고 닫을까요?")) return;
    adminEl.hidden = true;
    adminEl.replaceChildren();
    token = null;  // 다음에 열 때 비밀번호를 다시 물음
    draft = null;
    clearTimeout(idleTimer);
    clearTimeout(previewTimer);
    if (previewURL) URL.revokeObjectURL(previewURL);
    previewURL = null;
  }

  function touch() {
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => closeAdmin(true), IDLE_CLOSE_MS);
  }

  // ---------- 틀 ----------

  function el(tag, attrs, ...children) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "class") e.className = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (v === true) e.setAttribute(k, "");
      else if (v !== false && v != null) e.setAttribute(k, v);
    }
    for (const c of children.flat()) {
      if (c != null && c !== false) e.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return e;
  }

  function buildShell() {
    const nav = el("nav", { class: "admin-tabs" },
      TABS.map(([key, label]) => el("button", { type: "button", "data-tab": key, onclick: () => switchTab(key) }, label)));
    adminEl.replaceChildren(el("div", { class: "admin-box" },
      el("header", { class: "admin-head" },
        el("h2", {}, "설정"),
        el("span", { class: "admin-printer", id: "adminPrinter" }),
        el("button", { type: "button", class: "btn ghost", onclick: () => closeAdmin(false) }, "닫기")),
      el("div", { class: "admin-main" },
        nav,
        el("div", { class: "admin-form", id: "adminForm" }),
        el("aside", { class: "admin-preview" },
          el("div", { class: "pv-head" },
            el("span", {}, "영수증 미리보기"),
            el("button", { type: "button", class: "btn small ghost", onclick: retakePreviewPhoto }, "사진 다시 찍기")),
          el("div", { class: "pv-paper" }, el("img", { id: "pvImg", alt: "영수증 미리보기" })),
          el("p", { class: "pv-note", id: "pvNote" }))),
      el("footer", { class: "admin-foot" },
        el("span", { class: "admin-msg", id: "adminMsg" }),
        el("button", { type: "button", class: "btn ghost", id: "revertBtn", onclick: revert }, "되돌리기"),
        el("button", { type: "button", class: "btn primary", id: "saveBtn", onclick: save }, "저장"))));
    renderPrinterStatus();
  }

  function renderPrinterStatus() {
    const p = info.printer;
    const s = $("adminPrinter");
    if (!s) return;
    s.textContent = p.ok ? p.label : `${p.label}: ${p.message}`;
    s.classList.toggle("bad", !p.ok);
  }

  function switchTab(key) {
    tab = key;
    renderTab();
    schedulePreview();
    if (key === "stats") loadStats();
  }

  function message(text, bad) {
    const m = $("adminMsg");
    if (!m) return;
    m.textContent = text || "";
    m.classList.toggle("bad", !!bad);
  }

  function changed() {
    $("saveBtn").classList.toggle("attention", isDirty());
    message(isDirty() ? "저장하지 않은 변경이 있어요" : "");
    schedulePreview();
  }

  // ---------- 입력 도구 ----------

  // "printer.name" 같은 경로로 draft 값을 읽고 씀
  function bind(path) {
    const keys = path.split(".");
    return {
      get: () => keys.reduce((o, k) => o[k], draft),
      set: (v) => {
        const last = keys[keys.length - 1];
        keys.slice(0, -1).reduce((o, k) => o[k], draft)[last] = v;
        changed();
      },
    };
  }

  function field(label, control, hint) {
    return el("div", { class: "field" },
      el("div", { class: "field-label" }, label),
      el("div", { class: "field-control" }, control, hint ? el("div", { class: "hint-text" }, hint) : null));
  }

  function seg(b, options) {
    const wrap = el("div", { class: "seg" });
    const render = () => {
      for (const btn of wrap.children) btn.classList.toggle("on", btn.dataset.value === String(b.get()));
    };
    for (const [value, label] of options) {
      wrap.append(el("button", { type: "button", "data-value": String(value), onclick: () => { b.set(value); render(); } }, label));
    }
    render();
    return wrap;
  }

  function toggle(b, onText = "켜짐", offText = "꺼짐") {
    const btn = el("button", { type: "button", class: "switch" });
    const render = () => {
      btn.classList.toggle("on", !!b.get());
      btn.textContent = b.get() ? onText : offText;
    };
    btn.addEventListener("click", () => { b.set(!b.get()); render(); });
    render();
    return btn;
  }

  function stepper(b, min, max, unit) {
    const value = el("span", { class: "step-value" });
    const render = () => { value.textContent = `${b.get()}${unit}`; };
    const step = (d) => { b.set(Math.max(min, Math.min(max, Number(b.get()) + d))); render(); };
    render();
    return el("div", { class: "stepper" },
      el("button", { type: "button", onclick: () => step(-1) }, "−"), value,
      el("button", { type: "button", onclick: () => step(1) }, "+"));
  }

  function slider(b, min, max, step, format, invert) {
    const value = el("span", { class: "slider-value" });
    const toUi = (v) => (invert ? min + max - v : v);
    const input = el("input", { type: "range", min, max, step, value: toUi(Number(b.get())) });
    const render = () => { value.textContent = format(Number(b.get())); };
    input.addEventListener("input", () => { b.set(Math.round(toUi(Number(input.value)) * 100) / 100); render(); });
    render();
    return el("div", { class: "slider" }, input, value);
  }

  function textInput(b, placeholder, maxlength = 100) {
    const input = el("input", { type: "text", class: "text", placeholder, maxlength, value: b.get() ?? "" });
    input.addEventListener("input", () => b.set(input.value));
    return input;
  }

  function select(b, options) {
    const s = el("select", { class: "text" },
      options.map(([value, label]) => el("option", { value }, label)));
    s.value = b.get();
    s.addEventListener("change", () => b.set(s.value));
    return s;
  }

  // ---------- 탭 ----------

  function renderTab() {
    for (const btn of adminEl.querySelectorAll(".admin-tabs button")) btn.classList.toggle("on", btn.dataset.tab === tab);
    const form = $("adminForm");
    form.replaceChildren(...({
      shoot: tabShoot, receipt: tabReceipt, quality: tabQuality, printer: tabPrinter, stats: tabStats, pin: tabPin,
    }[tab])());
    form.scrollTop = 0;
  }

  function tabShoot() {
    const camera = select(bind("camera_name"), [["", "자동 (가상·적외선 카메라 제외)"]]);
    if (draft.camera_name) camera.append(el("option", { value: draft.camera_name }, draft.camera_name));
    camera.value = draft.camera_name;
    if (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {
      navigator.mediaDevices.enumerateDevices().then((devices) => {
        for (const d of devices) {
          if (d.kind === "videoinput" && d.label && d.label !== draft.camera_name) {
            camera.append(el("option", { value: d.label }, d.label));
          }
        }
      });
    }
    return [
      field("사진 구성", seg(bind("layout"), Object.entries(info.layouts)),
        "4컷 2×2는 사진 한 칸의 폭이 용지의 절반이에요"),
      field("타이머", stepper(bind("countdown"), 0, 10, "초"), "0이면 버튼을 누르자마자 찍어요. 여러 컷이면 컷마다 다시 셉니다"),
      field("좌우 반전", toggle(bind("mirror")), "거울처럼 보여요. 출력물도 화면과 똑같이 나와요"),
      field("결과 화면 시간", stepper(bind("result_seconds"), 3, 60, "초")),
      field("화면 항상 켜짐", toggle(bind("keep_awake")), "행사 중에 화면이 꺼지지 않게 해요. 노트북 절전은 윈도우 설정에서 따로 꺼 주세요"),
      field("카메라", camera, "카메라가 여러 개일 때 고르세요"),
    ];
  }

  function assetControl(slot, label, hint) {
    const has = info.assets[slot];
    const file = el("input", { type: "file", accept: "image/png,image/jpeg", hidden: true });
    file.addEventListener("change", async () => {
      if (!file.files.length) return;
      message("올리는 중…");
      try {
        applyAssetResult(slot, await call("POST", `/api/admin/upload?slot=${slot}`, file.files[0]));
        message(`${label}를 올렸어요`);
      } catch (e) {
        message(e.message, true);
      }
    });
    const remove = async () => {
      try {
        applyAssetResult(slot, await call("POST", `/api/admin/upload?slot=${slot}`, new Blob([], { type: "image/png" })));
        message(`${label}를 지웠어요`);
      } catch (e) {
        message(e.message, true);
      }
    };
    return el("div", { class: "asset" },
      el("div", { class: "asset-thumb" }, has ? el("img", { src: `/assets/${slot}.png?t=${Date.now()}`, alt: label }) : "없음"),
      el("div", { class: "asset-buttons" },
        el("button", { type: "button", class: "btn small", onclick: () => file.click() }, has ? "바꾸기" : "이미지 올리기"),
        has ? el("button", { type: "button", class: "btn small ghost", onclick: remove }, "지우기") : null,
        file),
      hint ? el("div", { class: "hint-text" }, hint) : null);
  }

  // 이미지 올리기는 바로 저장됨. 다른 고친 값은 그대로 두고 이미지 경로만 반영
  function applyAssetResult(slot, res) {
    info.assets = res.assets;
    const saved = JSON.parse(savedJSON);
    saved[slot] = res.settings[slot];
    savedJSON = JSON.stringify(saved);
    draft[slot] = res.settings[slot];
    renderTab();
    changed();
  }

  const ALIGN_OPTIONS = [["left", "왼쪽"], ["center", "가운데"], ["right", "오른쪽"]];

  function tabReceipt() {
    const list = el("div", { class: "texts" });
    draft.texts.forEach((t, i) => {
      const b = (key) => ({ get: () => draft.texts[i][key], set: (v) => { draft.texts[i][key] = v; changed(); } });
      const move = (d) => {
        const j = i + d;
        if (j < 0 || j >= draft.texts.length) return;
        [draft.texts[i], draft.texts[j]] = [draft.texts[j], draft.texts[i]];
        renderTab();
        changed();
      };
      list.append(el("div", { class: "text-row" },
        textInput(b("text"), "문구를 입력하세요", 200),
        el("div", { class: "text-row-opts" },
          seg(b("position"), [["top", "사진 위"], ["bottom", "사진 아래"]]),
          seg(b("size"), [["large", "크게"], ["medium", "보통"], ["small", "작게"]]),
          seg(b("align"), ALIGN_OPTIONS),
          el("div", { class: "row-buttons" },
            el("button", { type: "button", class: "btn small ghost", title: "위로", onclick: () => move(-1) }, "↑"),
            el("button", { type: "button", class: "btn small ghost", title: "아래로", onclick: () => move(1) }, "↓"),
            el("button", { type: "button", class: "btn small ghost danger", onclick: () => {
              draft.texts.splice(i, 1);
              renderTab();
              changed();
            } }, "삭제")))));
    });
    const add = el("button", { type: "button", class: "btn small", onclick: () => {
      if (draft.texts.length >= 12) return message("문구는 12개까지 넣을 수 있어요", true);
      draft.texts.push({ text: "", position: "bottom", size: "medium", align: "center" });
      renderTab();
      changed();
      const inputs = $("adminForm").querySelectorAll(".text-row input");
      if (inputs.length) inputs[inputs.length - 1].focus();
    } }, "+ 문구 추가");

    const now = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    const example = (f) => f.replace(/%Y/g, now.getFullYear()).replace(/%m/g, pad(now.getMonth() + 1))
      .replace(/%d/g, pad(now.getDate())).replace(/%H/g, pad(now.getHours())).replace(/%M/g, pad(now.getMinutes()))
      .replace(/%S/g, pad(now.getSeconds())).replace(/%y/g, pad(now.getFullYear() % 100));
    const formats = DATE_FORMATS.includes(draft.date_format) ? DATE_FORMATS : [draft.date_format, ...DATE_FORMATS];
    const ratio = draft.ratio.split(":").map(Number);
    const frameSize = `${ratio[0] * 300}×${ratio[1] * 300}`;

    return [
      field("문구", el("div", {}, list, add), "위에서부터 순서대로 들어가요. 키오스크 화면 제목은 '사진 위' 첫 번째 문구예요"),
      field("날짜", el("div", { class: "field-stack" },
        seg(bind("date_position"), [["off", "끄기"], ["top", "사진 위"], ["bottom", "사진 아래"]]),
        seg(bind("date_align"), ALIGN_OPTIONS))),
      field("날짜 형식", select(bind("date_format"), formats.map((f) => [f, example(f)]))),
      field("위 로고", el("div", { class: "field-stack" }, assetControl("logo_top", "위 로고"),
        seg(bind("logo_top_align"), ALIGN_OPTIONS),
        slider(bind("logo_top_size"), 20, 100, 5, (v) => `폭 ${v}%`))),
      field("아래 로고", el("div", { class: "field-stack" }, assetControl("logo_bottom", "아래 로고"),
        seg(bind("logo_bottom_align"), ALIGN_OPTIONS),
        slider(bind("logo_bottom_size"), 20, 100, 5, (v) => `폭 ${v}%`))),
      field("사진 프레임", assetControl("frame", "프레임",
        `사진 위에 겹치는 테두리예요. 가운데가 투명한 PNG를 사진 비율(${draft.ratio})로 만들어 주세요. 예: ${frameSize}`)),
    ];
  }

  function tabQuality() {
    return [
      field("밝기", slider(bind("gamma"), 0.5, 1.4, 0.05, (v) => (v === 0.8 ? "기본" : v < 0.8 ? "밝게" : "어둡게") + ` (${v.toFixed(2)})`, true),
        "오른쪽일수록 밝아요. 감열지는 어둡게 나오는 편이라 기본이 조금 밝게 잡혀 있어요"),
      field("대비", slider(bind("contrast"), 0.6, 1.6, 0.05, (v) => (v === 1 ? "기본" : v > 1 ? "진하게" : "부드럽게") + ` (${v.toFixed(2)})`),
        "오른쪽일수록 밝은 곳과 어두운 곳의 차이가 커져요"),
      field("잡티 줄이기", toggle(bind("clean")),
        "밝은 곳(얼굴·배경)에 흩어지는 외딴 점과 카메라 잡티를 없애요. 아주 작은 디테일까지 살리고 싶으면 끄세요"),
      field("선명도", seg(bind("sharpen"), [["off", "끄기"], ["weak", "약하게"], ["strong", "강하게"]]),
        "켜면 또렷해지지만 점(잡티)도 늘어나요"),
      field("점 찍는 방식", seg(bind("dither"),
        [["smooth", "부드럽게"], ["atkinson", "깔끔하게"], ["halftone", "망점"], ["sharp", "선명하게"]]),
        "부드럽게: 사진처럼 자연스러움 · 깔끔하게: 밝은 곳이 깨끗하고 또렷함 (어두운 곳은 진해짐) · 망점: 신문 인쇄 같은 둥근 점 · 선명하게: 회색 없이 흑백 그림체"),
      field("점 크기", seg(bind("dot_size"), [[1, "1배 (기본)"], [2, "2배"], [3, "3배"]]), "크게 하면 픽셀이 보이는 레트로 느낌이 나요"),
    ];
  }

  // 오른쪽 미리보기 그대로 출력 (기록·이벤트 탭에서는 당첨 영수증까지)
  function testPrintButton(label) {
    const btn = el("button", { type: "button", class: "btn", onclick: async () => {
      btn.disabled = true;
      message("테스트 출력 중…");
      try {
        const res = await call("POST", "/api/admin/test-print", previewBody());
        message(res.printed ? "테스트 출력을 보냈어요 (기록에는 안 남아요)" : "미리보기 모드라 출력하지 않았어요");
      } catch (e) {
        message(e.message, true);
      } finally {
        btn.disabled = false;
      }
    } }, label);
    return btn;
  }

  function tabPrinter() {
    const p = info.printer;
    const windowsNames = info.printers.filter((n) => !n.startsWith("/dev/"));
    const off = { get: () => draft.printer.type !== "none", set: (v) => { draft.printer.type = v ? "auto" : "none"; changed(); } };
    const testBtn = testPrintButton("테스트 출력");
    const items = [
      field("지금 프린터", el("div", { class: !p.ok ? "status bad" : p.kind === "preview" ? "status" : "status ok" }, p.label, p.message ? ` · ${p.message}` : ""),
        "프린터 설정을 바꾸면 저장할 때 다시 찾아요"),
      field("프린터 사용", toggle(off, "사용", "끔 (항상 미리보기)")),
    ];
    if (windowsNames.length) {
      items.push(field("프린터 선택", select(bind("printer.name"),
        [["", "자동으로 찾기 (이름에 BIXOLON·SRP)"], ...windowsNames.map((n) => [n, n])])));
    }
    items.push(
      field("용지 폭", seg(bind("paper_dots"), [[512, "512점 (빅솔론·엡손)"], [576, "576점 (중국산)"]]),
        "출력물 오른쪽이 잘리면 512, 오른쪽에 빈 띠가 남으면 576으로 바꾸세요"),
      field("다 뽑고 자르기", toggle(bind("cut"))),
      field("테스트 출력", testBtn, "오른쪽 미리보기를 그대로 뽑아요. 저장하지 않은 설정도 그대로 적용돼요"),
    );
    return items;
  }

  function tabStats() {
    const winnerText = { get: () => (Array.isArray(draft.winner_numbers) ? draft.winner_numbers.join(", ") : draft.winner_numbers),
      set: (v) => { draft.winner_numbers = v; changed(); } };
    const box = el("div", { id: "statsBox" }, renderStats());
    const name = el("input", { type: "text", class: "text", placeholder: "새 행사 이름 (예: 민지·준호 결혼식)", maxlength: 60 });
    return [
      box,
      field("당첨 번호", textInput(winnerText, "예: 50, 100", 200),
        "이 번째로 찍은 손님이 당첨돼요. 쉼표로 여러 개 적을 수 있어요. 당첨되면 사진 영수증을 자른 뒤 당첨 영수증이 한 장 더 나와요"),
      field("당첨 제목", textInput(bind("winner_title"), "축하합니다! {n}번째 당첨!"), "당첨 영수증의 검은 띠에 들어가요. {n} 자리에 번호가 들어가요"),
      field("안내 문구", textInput(bind("winner_message"), "이 영수증을 직원에게 보여주세요")),
      field("당첨 영수증 시험", testPrintButton("당첨 영수증까지 테스트 출력"),
        "오른쪽 미리보기처럼 사진 영수증과 당첨 영수증을 뽑아 봐요. 기록에는 안 남아요"),
      field("새 행사 시작", el("div", { class: "inline" }, name,
        el("button", { type: "button", class: "btn", onclick: async () => {
          if (!window.confirm("새 행사를 시작할까요? 촬영 번호가 1번부터 다시 시작돼요.")) return;
          try {
            stats = await call("POST", "/api/admin/new-event", { name: name.value });
            name.value = "";
            $("statsBox").replaceChildren(renderStats());
            message("새 행사를 시작했어요");
          } catch (e) {
            message(e.message, true);
          }
        } }, "시작")), "지금까지 기록은 그대로 남아요"),
    ];
  }

  async function exportEvent(eventId) {
    try {
      const res = await call("POST", "/api/admin/export", eventId ? { event_id: eventId } : {});
      message(`저장했어요: ${res.path}`);
    } catch (e) {
      message(e.message, true);
    }
  }

  function renderStats() {
    if (!stats) return el("p", { class: "hint-text" }, "기록을 불러오는 중…");
    const c = stats.current;
    const time = (s) => s.slice(5, 16).replace("-", "/");
    return el("div", { class: "stats" },
      el("div", { class: "stats-head" },
        el("div", {}, el("div", { class: "stats-name" }, c.name), el("div", { class: "hint-text" }, `${time(c.started_at)} 시작`)),
        el("button", { type: "button", class: "btn small", onclick: () => exportEvent(null) }, "엑셀 파일로 저장")),
      el("div", { class: "stats-nums" },
        el("div", {}, el("b", {}, c.shots), "찍은 수"),
        el("div", {}, el("b", {}, c.prints), "뽑은 수"),
        el("div", {}, el("b", {}, c.winners.length), "당첨")),
      c.winners.length
        ? el("div", { class: "winners" }, c.winners.map((w) => el("span", {}, `${w.number}번째 · ${time(w.taken_at).slice(6)}`)))
        : null,
      stats.events.length > 1 ? el("details", { class: "past" },
        el("summary", {}, `지난 행사 ${stats.events.length - 1}개`),
        el("table", {}, el("tbody", {}, stats.events.slice(1).map((ev) => el("tr", {},
          el("td", {}, ev.name), el("td", {}, time(ev.started_at)),
          el("td", {}, `찍은 수 ${ev.shots}`), el("td", {}, `뽑은 수 ${ev.prints}`),
          el("td", {}, el("button", { type: "button", class: "btn small ghost", onclick: () => exportEvent(ev.id) }, "저장"))))))) : null);
  }

  async function loadStats() {
    try {
      stats = await call("GET", "/api/admin/stats");
      const box = $("statsBox");
      if (box) box.replaceChildren(renderStats());
    } catch (e) {
      message(e.message, true);
    }
  }

  function tabPin() {
    const a = el("input", { type: "password", class: "text pin-input", inputmode: "numeric", maxlength: 4, placeholder: "숫자 4자리" });
    const b = el("input", { type: "password", class: "text pin-input", inputmode: "numeric", maxlength: 4, placeholder: "한 번 더" });
    return [
      field("새 비밀번호", el("div", { class: "inline" }, a, b,
        el("button", { type: "button", class: "btn", onclick: async () => {
          if (!/^\d{4}$/.test(a.value)) return message("비밀번호는 숫자 4자리예요", true);
          if (a.value !== b.value) return message("두 번 입력한 비밀번호가 달라요", true);
          try {
            await call("POST", "/api/admin/settings", { settings: { admin_pin: a.value } });
            a.value = b.value = "";
            message("비밀번호를 바꿨어요");
          } catch (e) {
            message(e.message, true);
          }
        } }, "바꾸기")), "잊어버리면 config.json의 admin_pin을 고치면 돼요"),
    ];
  }

  // ---------- 미리보기 ----------

  function previewBody() {
    const body = { settings: draft, winner: tab === "stats" };
    if (previewImage) body.images = [previewImage];
    return body;
  }

  async function retakePreviewPhoto() {
    try {
      const blob = window.Booth && (await window.Booth.captureFrame());
      previewImage = blob ? await window.Booth.blobToBase64(blob) : null;
    } catch (_) {
      previewImage = null;
    }
    schedulePreview(0);
  }

  function schedulePreview(delay = 500) {
    clearTimeout(previewTimer);
    previewTimer = setTimeout(renderPreview, delay);
  }

  async function renderPreview() {
    if (!draft) return;
    const seq = ++previewSeq;
    const note = $("pvNote");
    note.textContent = "만드는 중…";
    try {
      const blob = await call("POST", "/api/admin/preview", previewBody(), true);
      if (seq !== previewSeq || !draft) return;
      if (previewURL) URL.revokeObjectURL(previewURL);
      previewURL = URL.createObjectURL(blob);
      $("pvImg").src = previewURL;
      note.textContent = (previewImage ? "지금 카메라 화면으로 만들었어요" : "카메라가 없어서 마지막 사진이나 시험용 그림으로 만들었어요")
        + (tab === "stats" ? " · 아래는 당첨 영수증 (자른 뒤 한 장 더)" : "");
    } catch (e) {
      if (seq === previewSeq) note.textContent = e.message;
    }
  }

  // ---------- 저장 ----------

  async function save() {
    const btn = $("saveBtn");
    btn.disabled = true;
    try {
      info = await call("POST", "/api/admin/settings", { settings: draft });
      draft = clone(info.settings);
      savedJSON = JSON.stringify(draft);
      renderPrinterStatus();
      renderTab();
      changed();
      message("저장했어요. 바로 적용돼요");
      window.dispatchEvent(new Event("booth:settings-saved"));
    } catch (e) {
      message(e.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  function revert() {
    draft = JSON.parse(savedJSON);
    renderTab();
    changed();
    message("저장된 설정으로 되돌렸어요");
  }

  adminEl.addEventListener("pointerdown", touch);
  adminEl.addEventListener("input", touch);

  // ---------- 키보드 ----------

  document.addEventListener("keydown", (e) => {
    if (!pinEl.hidden) {
      if (/^\d$/.test(e.key)) pinKey(e.key);
      else if (e.key === "Backspace") pinKey("back");
      else if (e.key === "Escape") pinKey("close");
      else return;
      e.preventDefault();
    } else if (!adminEl.hidden && e.key === "Escape") {
      e.preventDefault();
      closeAdmin(false);
    }
  });

  window.BoothAdmin = {
    open: () => { if (pinEl.hidden && adminEl.hidden) showPin(); },
    isOpen: () => !pinEl.hidden || !adminEl.hidden,
  };
})();

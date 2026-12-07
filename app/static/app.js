const $ = (id) => document.getElementById(id);

let appState = null;
let lastLogCount = 0;

async function api(method, path, body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

function renderDevice(dev, edlDevs, cfg) {
  const pill = $("device-pill");
  const modeMap = {
    adb: ["ADB 연결됨", "pill pill-adb"],
    fastboot: ["Fastboot 연결됨", "pill pill-fastboot"],
    edl: ["EDL 9008 연결됨", "pill pill-edl"],
    disconnected: ["미연결", "pill pill-off"],
  };
  const [label, cls] = modeMap[dev.mode] || modeMap.disconnected;
  pill.textContent = label;
  pill.className = cls;

  $("dev-mode").textContent = dev.mode || "disconnected";
  $("dev-serial").textContent = dev.serial || "-";
  $("dev-model").textContent =
    dev.model || dev.product ? `${dev.model || dev.product} (${dev.slot_suffix || "?"})` : "-";

  if (dev.mode === "adb") {
    $("dev-lock").textContent = `locked=${dev.flash_locked || "?"}, ${dev.verified_boot_state || "?"}, ${dev.verity_mode || "?"}`;
  } else if (dev.mode === "fastboot") {
    $("dev-lock").textContent = `unlocked=${dev.fastboot_unlocked || "?"}, secure=${dev.fastboot_secure || "?"}`;
  } else {
    $("dev-lock").textContent = "-";
  }

  const edlText =
    edlDevs && edlDevs.length > 0
      ? edlDevs.map((e) => e.port || e.name).join(", ")
      : dev.edl_port || "감지 안 됨";
  $("dev-edl").textContent = edlText;
  $("cfg-backend").textContent = `${cfg.effective_edl_backend} (${cfg.platform})`;

  const warnBox = $("device-warnings");
  if (dev.warnings && dev.warnings.length > 0) {
    warnBox.textContent = "⚠️ " + dev.warnings.join(" | ");
    warnBox.classList.remove("hidden");
  } else {
    warnBox.classList.add("hidden");
  }
}

function renderReadiness(appRoot, files, cfg) {
  if ($("app-root-path")) {
    $("app-root-path").textContent = appRoot || cfg.app_root || "-";
  }
  const chips = $("readiness-chips");
  if (chips && Array.isArray(files)) {
    chips.innerHTML = files
      .map((f) => {
        const cls = f.present
          ? "file-chip file-chip-ok"
          : f.scope === "unlock"
            ? "file-chip file-chip-warn"
            : "file-chip file-chip-miss";
        const icon = f.present ? "✓" : f.scope === "unlock" ? "!" : "✕";
        const suffix = f.scope === "unlock" ? " (Unlock 필수)" : "";
        return `<span class="${cls}" title="${f.note}&#10;권장 위치: ${f.expected_abs}">${icon} ${f.label}${suffix}</span>`;
      })
      .join("");
  }

  const snItem = Array.isArray(files) ? files.find((f) => f.key === "sn_img") : null;
  const snBanner = $("unlock-sn-banner");
  if (snBanner && snItem) {
    if (snItem.present) {
      snBanner.className = "alert alert-success";
      snBanner.innerHTML = `<strong>✓ 기기 전용 <code>sn.img</code> 감지됨:</strong> <code>${snItem.path}</code> (${snItem.size_bytes.toLocaleString()} bytes) — 1단계 백업 시 백업 세션에도 함께 보관됩니다.`;
    } else {
      snBanner.className = "alert alert-warn";
      snBanner.innerHTML = `<strong>⚠️ <code>sn.img</code> 미감지 (Unlock 필수):</strong> 본인 기기 시리얼로 레노버에서 발급받은 <code>sn.img</code>를 <code>${snItem.expected_abs}</code> 위치에 넣어 주세요. (<code>sn.img</code>가 없어도 1단계 파티션 백업은 먼저 진행할 수 있습니다.)`;
    }
  }

  const snInput = $("unlock-sn-path");
  if (snInput && document.activeElement !== snInput && !snInput.value.trim() && snItem?.present) {
    snInput.value = snItem.path;
  }

  const reqTable = $("required-files-table");
  if (reqTable && Array.isArray(files)) {
    reqTable.innerHTML = files
      .map((f) => {
        const badge = f.present
          ? `<span class="status-badge status-success">준비됨</span>`
          : f.scope === "unlock"
            ? `<span class="status-badge status-idle">Unlock 전용 미배치</span>`
            : `<span class="status-badge status-error">필수 파일 없음</span>`;
        return `
          <div class="session-item">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
              <div><strong>${f.label}</strong> · ${f.required_for}</div>
              ${badge}
            </div>
            <div style="margin-top:4px;">권장 배치 위치: <code>${f.expected_rel}</code> ${f.present ? `· 인식됨: <code>${f.path}</code>` : ""}</div>
            <div style="color:var(--muted);font-size:11.5px;margin-top:2px;">${f.note}</div>
          </div>`;
      })
      .join("");
  }
}

function renderSessions(sessions) {
  const unlockSel = $("unlock-session-select");
  const relockSel = $("relock-session-select");
  const prevUnlock = unlockSel.value;
  const prevRelock = relockSel.value;

  const optsHtml = (allowAuto) => {
    const rows = [];
    if (allowAuto) {
      rows.push(`<option value="">(백업 자동 생성 — 기존 백업 없음)</option>`);
    } else {
      rows.push(`<option value="">(선택 안 함 — 1단계 백업을 먼저 권장)</option>`);
    }
    for (const s of sessions) {
      const tag = s.dry_run ? " [DRY-RUN]" : "";
      const gpt = s.has_lun0_gpt ? "LUN0 GPT OK" : "GPT 없음";
      rows.push(
        `<option value="${s.path}">${s.name}${tag} · 파티션 ${s.partition_count}개 · ${gpt}</option>`
      );
    }
    return rows.join("");
  };

  unlockSel.innerHTML = optsHtml(false);
  relockSel.innerHTML = optsHtml(true);

  if (prevUnlock) unlockSel.value = prevUnlock;
  else if (sessions.length > 0) unlockSel.value = sessions[0].path;

  if (prevRelock) relockSel.value = prevRelock;
  else if (sessions.length > 0) relockSel.value = sessions[0].path;

  const list = $("sessions-table");
  if (!sessions.length) {
    list.innerHTML = `<div class="session-item">아직 저장된 백업 세션이 없습니다. Unlock 1단계 또는 Relock 1단계를 실행하면 자동으로 생성됩니다.</div>`;
  } else {
    list.innerHTML = sessions
      .map(
        (s) => `
      <div class="session-item">
        <div><strong>${s.name}</strong> ${s.dry_run ? "[DRY-RUN]" : ""} ${s.relock_prepared ? "· Relock 준비됨" : ""} ${s.has_sn_img ? "· sn.img 보관됨" : ""}</div>
        <div>시리얼: ${s.serial || "-"} · 슬롯: _${s.active_slot} · 백업 파티션: ${s.partition_count}개 · LUN 0 GPT: ${s.has_lun0_gpt ? "정상" : "없음"}</div>
        <div style="color:var(--muted);font-size:11.5px;margin-top:2px;">${s.path}</div>
      </div>`
      )
      .join("");
  }
}

function renderConfig(cfg) {
  $("dryrun-checkbox").checked = Boolean(cfg.dry_run);
  $("dryrun-checkbox").closest(".dryrun-toggle").classList.toggle("active", Boolean(cfg.dry_run));

  if (document.activeElement?.tagName !== "INPUT" && document.activeElement?.tagName !== "SELECT") {
    $("cfg-edl-backend").value = cfg.edl_backend || "auto";
    $("cfg-backups-dir").value = cfg.backups_dir || "";
    $("cfg-adb-path").value = cfg.adb_path || "";
    $("cfg-fastboot-path").value = cfg.fastboot_path || "";
    $("cfg-loader-path").value = cfg.loader_path || "";
    if ($("cfg-sn-img-path")) $("cfg-sn-img-path").value = cfg.sn_img_path || "";
    $("cfg-qsahara-path").value = cfg.qsahara_path || "";
    $("cfg-fh-loader-path").value = cfg.fh_loader_path || "";
    if ($("cfg-qdl-path")) $("cfg-qdl-path").value = cfg.qdl_path || "";
    $("cfg-edl-python").value = cfg.edl_python_path || "";
    $("cfg-edl-script").value = cfg.edl_script_path || "";
  }
}

function renderJob(job) {
  const badge = $("job-status-badge");
  const statusMap = {
    idle: ["대기 중", "status-badge status-idle"],
    running: [`실행 중: ${job.job_name}`, "status-badge status-running"],
    success: [`완료: ${job.job_name}`, "status-badge status-success"],
    error: [`오류: ${job.job_name}`, "status-badge status-error"],
  };
  const [text, cls] = statusMap[job.status] || statusMap.idle;
  badge.textContent = text;
  badge.className = cls;

  const actionBtns = [
    "btn-unlock-backup",
    "btn-unlock-execute",
    "btn-relock-prepare",
    "btn-relock-lock",
    "btn-relock-restore",
    "btn-verify",
    "btn-check-abl",
    "btn-reboot-edl-1",
    "btn-reboot-fb-1",
    "btn-reboot-fb-2",
    "btn-fb-reboot",
  ];
  for (const id of actionBtns) {
    const el = $(id);
    if (el) el.disabled = Boolean(job.running);
  }

  if (job.logs && job.logs.length !== lastLogCount) {
    const pre = $("log-output");
    pre.textContent = job.logs.length ? job.logs.join("\n") : "로그가 비어 있습니다.";
    pre.scrollTop = pre.scrollHeight;
    lastLogCount = job.logs.length;
  }
}

async function refreshState() {
  try {
    const data = await api("GET", "/api/state");
    appState = data;
    $("app-title").textContent = `${data.app_name} v${data.version}`;
    renderDevice(data.device, data.edl_devices, data.config);
    renderReadiness(data.app_root, data.required_files, data.config);
    renderSessions(data.sessions);
    renderConfig(data.config);
    renderJob(data.job);
  } catch (err) {
    // Ignore transient errors during shutdown
  }
}

async function triggerAction(name, payload = {}) {
  try {
    await api("POST", `/api/action/${name}`, payload);
    await refreshState();
  } catch (err) {
    alert(`실행 실패: ${err.message}`);
  }
}

// Tab switching
document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    $(`panel-${btn.dataset.tab}`).classList.add("active");
  });
});

// Topbar actions
$("btn-probe").addEventListener("click", async () => {
  try {
    await api("POST", "/api/probe", {});
    await refreshState();
  } catch (err) {
    alert(`기기 점검 오류: ${err.message}`);
  }
});

$("dryrun-checkbox").addEventListener("change", async (e) => {
  await api("POST", "/api/config", { dry_run: e.target.checked });
  await refreshState();
});

$("btn-shutdown").addEventListener("click", async () => {
  if (!confirm("BootloaderMod를 종료할까요?")) return;
  try {
    await api("POST", "/api/shutdown", {});
  } catch (_) {}
  document.body.innerHTML =
    '<div style="padding:48px;text-align:center;color:#93a4bc;"><h2>BootloaderMod가 종료되었습니다.</h2><p>이 브라우저 탭을 닫으셔도 됩니다.</p></div>';
});

$("btn-clear-logs").addEventListener("click", async () => {
  await api("POST", "/api/logs/clear", {});
  lastLogCount = -1;
  await refreshState();
});

// Unlock buttons
$("btn-unlock-backup").addEventListener("click", () => {
  triggerAction("unlock_backup", {
    edl_port: $("unlock-edl-port").value.trim(),
    slot: $("unlock-slot").value,
    sn_img_path: $("unlock-sn-path").value.trim(),
  });
});

$("btn-unlock-execute").addEventListener("click", () => {
  if (!$("unlock-confirm-check").checked) {
    alert("먼저 백업 완료 및 데이터 초기화 확인 체크박스를 체크해 주세요.");
    return;
  }
  const snPath = $("unlock-sn-path").value.trim();
  const hasDetectedSn = appState?.required_files?.some((f) => f.key === "sn_img" && f.present);
  if (!snPath && !hasDetectedSn) {
    alert("실행 폴더에 기기 전용 sn.img를 배치하거나 경로를 입력해 주세요.");
    return;
  }
  if (!confirm("부트로더 Unlock을 실행하면 내부 데이터가 공장 초기화됩니다. 계속할까요?")) return;
  triggerAction("unlock_execute", {
    sn_img_path: snPath,
    session_dir: $("unlock-session-select").value,
  });
});

// Relock buttons
$("btn-relock-prepare").addEventListener("click", () => {
  if (!confirm("1단계: 실기기 ABL 검증 후 LUN 0에 임시 proinfo GPT를 적용합니다. 계속할까요?")) return;
  triggerAction("relock_prepare", {
    session_dir: $("relock-session-select").value,
    edl_port: $("relock-edl-port").value.trim(),
    allow_digest_mismatch: $("relock-allow-digest").checked,
  });
});

$("btn-relock-lock").addEventListener("click", () => {
  if (!$("relock-confirm-check").checked) {
    alert("먼저 순정 ZUI 상태 및 공장 초기화 확인 체크박스를 체크해 주세요.");
    return;
  }
  if (!confirm("2단계: `fastboot flashing lock`을 실행합니다. 반드시 순정 ZUI 상태여야 합니다. 계속할까요?")) return;
  triggerAction("relock_lock", {});
});

$("btn-relock-restore").addEventListener("click", () => {
  const sdir = $("relock-session-select").value;
  if (!sdir) {
    alert("복원할 백업 세션을 먼저 선택해 주세요.");
    return;
  }
  if (!confirm("3단계: 선택한 백업 세션의 원본 LUN 0 GPT(rawdump)를 복원합니다. 계속할까요?")) return;
  triggerAction("relock_restore", {
    session_dir: sdir,
    edl_port: $("relock-edl-port").value.trim(),
  });
});

$("btn-verify").addEventListener("click", () => triggerAction("verify", {}));
$("btn-reboot-edl-1").addEventListener("click", () => triggerAction("reboot_edl", {}));
$("btn-reboot-fb-1").addEventListener("click", () => triggerAction("reboot_bootloader", {}));
$("btn-reboot-fb-2").addEventListener("click", () => triggerAction("reboot_bootloader", {}));
$("btn-fb-reboot").addEventListener("click", () => triggerAction("fastboot_reboot", {}));

$("btn-check-abl").addEventListener("click", () => {
  const p = $("check-abl-path").value.trim();
  if (!p) {
    alert("검사할 abl.elf 파일 경로를 입력해 주세요.");
    return;
  }
  triggerAction("check_abl", { abl_path: p });
});

$("btn-save-config").addEventListener("click", async () => {
  try {
    await api("POST", "/api/config", {
      edl_backend: $("cfg-edl-backend").value,
      backups_dir: $("cfg-backups-dir").value.trim(),
      adb_path: $("cfg-adb-path").value.trim(),
      fastboot_path: $("cfg-fastboot-path").value.trim(),
      loader_path: $("cfg-loader-path").value.trim(),
      sn_img_path: $("cfg-sn-img-path") ? $("cfg-sn-img-path").value.trim() : "",
      qsahara_path: $("cfg-qsahara-path").value.trim(),
      fh_loader_path: $("cfg-fh-loader-path").value.trim(),
      qdl_path: $("cfg-qdl-path") ? $("cfg-qdl-path").value.trim() : "",
      edl_python_path: $("cfg-edl-python").value.trim(),
      edl_script_path: $("cfg-edl-script").value.trim(),
    });
    alert("설정이 저장되었습니다.");
    await refreshState();
  } catch (err) {
    alert(`설정 저장 실패: ${err.message}`);
  }
});

// Initial load & live polling
refreshState();
setInterval(refreshState, 1200);

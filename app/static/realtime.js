(function () {
  let socket = null;
  let retryDelay = 1000;
  let heartbeatTimer = null;
  let isUnloading = false;

  const hrRoot = document.getElementById("homeroom-root");
  const rosterRoot = document.getElementById("roster-root");
  const adminRoot = document.getElementById("admin-root");

  // 1회만 DOM 인덱싱하여 매 클릭/WS 수신 시 O(1) 접근
  const hrAllCbs = [];
  const hrRowEntries = [];
  const hrCbByKey = new Map();
  const hrPchipByKey = new Map();
  const hrDayBtnBySid = new Map();
  const hrMobileAllBtns = Array.from(document.querySelectorAll('[data-mobile-class-all="1"]'));
  const hrHeadcountEl = document.getElementById("hr-present-students");
  const hrClassBtn = document.getElementById("class-all-present-btn");

  if (hrRoot) {
    const mobileDayBySid = new Map();
    hrRoot.querySelectorAll('[data-mobile-day-btn="1"]').forEach(function (mBtn) {
      const sid = mBtn.getAttribute("data-student-id") || "";
      if (!sid) return;
      if (!mobileDayBySid.has(sid)) mobileDayBySid.set(sid, []);
      mobileDayBySid.get(sid).push(mBtn);
    });

    hrRoot.querySelectorAll('[data-mobile-pchip="1"]').forEach(function (chip) {
      const key = (chip.getAttribute("data-student-id") || "") + "|" + (chip.getAttribute("data-period-code") || "");
      if (!hrPchipByKey.has(key)) hrPchipByKey.set(key, []);
      hrPchipByKey.get(key).push(chip);
    });

    hrRoot.querySelectorAll("tr[data-student-row]").forEach(function (row) {
      const rowCbs = Array.from(row.querySelectorAll('input[data-att-checkbox="1"]'));
      const dayBtn = row.querySelector(".student-day-btn");
      const sid = dayBtn ? (dayBtn.getAttribute("data-student-id") || "") : "";
      if (sid && dayBtn) hrDayBtnBySid.set(sid, dayBtn);

      rowCbs.forEach(function (cb) {
        hrAllCbs.push(cb);
        const key = (cb.getAttribute("data-student-id") || "") + "|" + (cb.getAttribute("data-period-code") || "");
        hrCbByKey.set(key, cb);
      });

      hrRowEntries.push({
        sid: sid,
        rowCbs: rowCbs,
        dayBtn: dayBtn,
        mobileDayBtns: sid ? (mobileDayBySid.get(sid) || []) : []
      });
    });
  }

  const rosterAllCbs = rosterRoot
    ? Array.from(rosterRoot.querySelectorAll('input[data-att-checkbox="1"]'))
    : [];
  const rosterCountEl = document.getElementById("roster-live-count");
  const rosterAllBtn = document.getElementById("lesson-all-present-btn");

  function pulseElement(el) {
    if (!el) return;
    el.classList.remove("is-live-updated");
    void el.offsetWidth;
    el.classList.add("is-live-updated");
    window.setTimeout(function () {
      el.classList.remove("is-live-updated");
    }, 600);
  }

  function refreshAllCountersAndButtons() {
    if (hrRoot) {
      let checkedSlots = 0;
      let attendedStudents = 0;
      const totalStudents = Number(hrRoot.getAttribute("data-student-total") || hrRowEntries.length);

      for (let i = 0; i < hrRowEntries.length; i += 1) {
        const entry = hrRowEntries[i];
        let rowCheckedCount = 0;
        for (let j = 0; j < entry.rowCbs.length; j += 1) {
          const cb = entry.rowCbs[j];
          const isChk = cb.checked;
          if (isChk) {
            checkedSlots += 1;
            rowCheckedCount += 1;
          }
          const key = entry.sid + "|" + (cb.getAttribute("data-period-code") || "");
          const chips = hrPchipByKey.get(key);
          if (chips) {
            for (let k = 0; k < chips.length; k += 1) {
              const chip = chips[k];
              chip.classList.toggle("is-checked", isChk);
              chip.setAttribute("aria-pressed", isChk ? "true" : "false");
            }
          }
        }

        if (rowCheckedCount > 0) attendedStudents += 1;
        const rowAllChecked = entry.rowCbs.length > 0 && rowCheckedCount === entry.rowCbs.length;
        if (entry.dayBtn) {
          entry.dayBtn.classList.toggle("is-selected", rowAllChecked);
          entry.dayBtn.setAttribute("data-all-checked", rowAllChecked ? "1" : "0");
        }
        for (let m = 0; m < entry.mobileDayBtns.length; m += 1) {
          const mBtn = entry.mobileDayBtns[m];
          mBtn.classList.toggle("is-selected", rowAllChecked);
          mBtn.setAttribute("data-all-checked", rowAllChecked ? "1" : "0");
        }
      }

      if (hrHeadcountEl) {
        hrHeadcountEl.textContent = "출석 " + attendedStudents + " / " + totalStudents + "명";
      }

      const isClassAllChecked = hrAllCbs.length > 0 && checkedSlots === hrAllCbs.length;
      if (hrClassBtn && hrAllCbs.length > 0) {
        hrClassBtn.setAttribute("data-all-checked", isClassAllChecked ? "1" : "0");
      }
      if (hrAllCbs.length > 0) {
        for (let i = 0; i < hrMobileAllBtns.length; i += 1) {
          hrMobileAllBtns[i].setAttribute("data-all-checked", isClassAllChecked ? "1" : "0");
        }
      }
    }

    if (rosterRoot) {
      let checkedCount = 0;
      for (let i = 0; i < rosterAllCbs.length; i += 1) {
        if (rosterAllCbs[i].checked) checkedCount += 1;
      }
      if (rosterCountEl) {
        rosterCountEl.textContent = "출석 " + checkedCount + " / " + rosterAllCbs.length + "명";
      }
      if (rosterAllBtn && rosterAllCbs.length > 0) {
        rosterAllBtn.setAttribute("data-all-checked", checkedCount === rosterAllCbs.length ? "1" : "0");
      }
    }

    if (adminRoot) {
      const studentRows = adminRoot.querySelectorAll("tr[data-admin-student-row]");
      const totalStudents = Number(adminRoot.getAttribute("data-total-students") || studentRows.length);
      if (studentRows.length > 0) {
        let dayAttended = 0;
        studentRows.forEach(function (row) {
          if (row.querySelector('[data-admin-slot="1"].is-present')) {
            dayAttended += 1;
          }
        });
        const overallBadge = document.getElementById("admin-overall-day-count");
        if (overallBadge) {
          overallBadge.textContent = "전체 출석 " + dayAttended + " / " + totalStudents + "명";
        }
      }
    }
  }

  function applyCheckboxUpdate(attDate, periodCode, studentId, checked) {
    if (hrRoot && (hrRoot.getAttribute("data-att-date") || "") === attDate) {
      const key = studentId + "|" + periodCode;
      const cb = hrCbByKey.get(key);
      if (cb && cb.checked !== checked) {
        cb.checked = checked;
        pulseElement(cb);
      }
      const chips = hrPchipByKey.get(key);
      if (chips) {
        chips.forEach(function (chip) {
          chip.classList.toggle("is-checked", checked);
          chip.setAttribute("aria-pressed", checked ? "true" : "false");
          pulseElement(chip);
        });
      }
    } else if (rosterRoot && (rosterRoot.getAttribute("data-att-date") || "") === attDate) {
      const cbSelector =
        'input[data-att-checkbox="1"]' +
        '[data-att-date="' + attDate + '"]' +
        '[data-period-code="' + periodCode + '"]' +
        '[data-student-id="' + studentId + '"]';
      rosterRoot.querySelectorAll(cbSelector).forEach(function (cb) {
        if (cb.checked !== checked) {
          cb.checked = checked;
          pulseElement(cb);
        }
      });
    }

    if (adminRoot && (adminRoot.getAttribute("data-att-date") || "") === attDate) {
      const adminSelector =
        '[data-admin-slot="1"]' +
        '[data-att-date="' + attDate + '"]' +
        '[data-period-code="' + periodCode + '"]' +
        '[data-student-id="' + studentId + '"]';
      adminRoot.querySelectorAll(adminSelector).forEach(function (badge) {
        badge.classList.toggle("is-present", checked);
        if (badge.classList.contains("admin-mini-dot")) {
          badge.textContent = checked ? "출석" : "-";
        } else {
          badge.textContent = checked ? "출석" : "미출석";
        }
        pulseElement(badge);
      });

      const adminCardSlotSelector =
        '[data-admin-card-slot="1"]' +
        '[data-att-date="' + attDate + '"]' +
        '[data-period-code="' + periodCode + '"]' +
        '[data-student-id="' + studentId + '"]';
      adminRoot.querySelectorAll(adminCardSlotSelector).forEach(function (chip) {
        chip.classList.toggle("is-present", checked);
        pulseElement(chip);
      });
    }
  }

  function applyReasonUpdate(attDate, studentId, reason) {
    const cleanReason = (reason || "").trim();

    const inputSelector =
      'input[data-reason-input="1"]' +
      '[data-att-date="' + attDate + '"]' +
      '[data-student-id="' + studentId + '"]';
    document.querySelectorAll(inputSelector).forEach(function (inp) {
      inp.setAttribute("data-last-saved", cleanReason);
      if (document.activeElement !== inp && inp.value !== cleanReason) {
        inp.value = cleanReason;
        pulseElement(inp);
      }
    });

    const rowSelector =
      'tr[data-reason-row-for="' + studentId + '"]' +
      '[data-att-date="' + attDate + '"]';
    document.querySelectorAll(rowSelector).forEach(function (reasonRow) {
      const textEl = reasonRow.querySelector('[data-reason-text-for="' + studentId + '"]');
      if (textEl) textEl.textContent = cleanReason;
      reasonRow.hidden = !cleanReason;
      const parentRow = document.querySelector('tr.roster-student-row[data-student-id="' + studentId + '"]');
      if (parentRow) {
        parentRow.classList.toggle("has-reason", Boolean(cleanReason));
      }
      if (cleanReason) pulseElement(reasonRow);
    });

    const roSelector =
      '[data-reason-readonly-for="' + studentId + '"]' +
      '[data-att-date="' + attDate + '"]';
    document.querySelectorAll(roSelector).forEach(function (el) {
      el.textContent = cleanReason;
      el.hidden = !cleanReason;
    });
  }

  function handleWsMessage(msg) {
    if (!msg || !msg.type) return;

    if (msg.type === "timetable_reloaded") {
      window.location.reload();
      return;
    }

    if (msg.type === "reason_updated") {
      applyReasonUpdate(msg.att_date, msg.student_id, msg.reason);
      return;
    }

    if (msg.type === "timetable_updated" && msg.lesson) {
      const sid = msg.student_id || "";
      const pCode = msg.period_code || "";
      const newSubj = msg.lesson.subject || "";

      if (hrRoot) {
        const key = sid + "|" + pCode;
        const cb = hrCbByKey.get(key);
        if (cb) {
          const td = cb.closest("td");
          const subjEl = td ? td.querySelector(".period-subj") : null;
          if (subjEl) {
            subjEl.textContent = newSubj;
            pulseElement(subjEl);
          }
        }
        const chips = hrPchipByKey.get(key);
        if (chips) {
          chips.forEach(function (chip) {
            chip.title = newSubj;
            const mpSubj = chip.querySelector(".mp-subj");
            if (mpSubj) mpSubj.textContent = newSubj;
            pulseElement(chip);
          });
        }
      }

      if (rosterRoot) {
        const currentLid = Number(rosterRoot.getAttribute("data-lesson-id") || "0");
        if (currentLid && (currentLid === Number(msg.old_lesson_id) || currentLid === Number(msg.lesson.lesson_id))) {
          window.location.reload();
        }
      }
      return;
    }

    if (msg.type === "attendance_updated") {
      applyCheckboxUpdate(msg.att_date, msg.period_code, msg.student_id, Boolean(msg.checked));
      refreshAllCountersAndButtons();
      return;
    }

    if (msg.type === "attendance_bulk_updated") {
      const checked = Boolean(msg.checked);
      if ((msg.scope === "student_day" || msg.scope === "student_from_period") && Array.isArray(msg.period_codes)) {
        msg.period_codes.forEach(function (pCode) {
          applyCheckboxUpdate(msg.att_date, pCode, msg.student_id, checked);
        });
      } else if (msg.scope === "lesson" && Array.isArray(msg.student_ids)) {
        msg.student_ids.forEach(function (sid) {
          applyCheckboxUpdate(msg.att_date, msg.period_code, sid, checked);
        });
      } else if (msg.scope === "class_day" && Array.isArray(msg.slots)) {
        msg.slots.forEach(function (slot) {
          applyCheckboxUpdate(msg.att_date, slot.period_code, slot.student_id, checked);
        });
      }
      refreshAllCountersAndButtons();
    }
  }

  function stopHeartbeat() {
    if (heartbeatTimer !== null) {
      window.clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
  }

  function connectWebSocket() {
    if (isUnloading || !("WebSocket" in window)) return;
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = protocol + "//" + window.location.host + "/ws/attendance";

    try {
      socket = new WebSocket(wsUrl);
    } catch (_err) {
      return;
    }

    socket.addEventListener("open", function () {
      retryDelay = 1000;
      stopHeartbeat();
      heartbeatTimer = window.setInterval(function () {
        if (socket && socket.readyState === WebSocket.OPEN) {
          try {
            socket.send("ping");
          } catch (_e) {}
        }
      }, 25000);
    });

    socket.addEventListener("message", function (event) {
      if (event.data === "pong") return;
      try {
        const data = JSON.parse(event.data);
        handleWsMessage(data);
      } catch (_err) {}
    });

    socket.addEventListener("close", function () {
      stopHeartbeat();
      if (isUnloading) return;
      window.setTimeout(connectWebSocket, retryDelay);
      retryDelay = Math.min(retryDelay * 2, 10000);
    });
  }

  window.addEventListener("pagehide", function () {
    isUnloading = true;
    stopHeartbeat();
    if (socket && socket.readyState === WebSocket.OPEN) {
      try {
        socket.close();
      } catch (_e) {}
    }
  });

  // 체크박스 이벤트 위임 바인딩
  document.addEventListener("change", async function (event) {
    const cb = event.target;
    if (!cb || !cb.matches || !cb.matches('input[data-att-checkbox="1"]')) return;

    const attDate = cb.getAttribute("data-att-date") || "";
    const periodCode = cb.getAttribute("data-period-code") || "";
    const studentId = cb.getAttribute("data-student-id") || "";
    const isCascade = cb.getAttribute("data-homeroom-cascade") === "1";
    const nextChecked = cb.checked;

    if (isCascade) {
      const fromPeriodNo = Number(cb.getAttribute("data-period-no") || "1");
      const day = hrRoot ? (hrRoot.getAttribute("data-day") || periodCode.charAt(0)) : periodCode.charAt(0);
      const row = cb.closest("tr[data-student-row]");
      const snapshot = [];

      if (row) {
        row.querySelectorAll('input[data-att-checkbox="1"]').forEach(function (otherCb) {
          const pNo = Number(otherCb.getAttribute("data-period-no") || "0");
          if (pNo >= fromPeriodNo) {
            snapshot.push({ el: otherCb, prev: otherCb.checked });
            otherCb.checked = nextChecked;
          }
        });
      }
      refreshAllCountersAndButtons();

      try {
        const res = await fetch("/api/attendance/homeroom-cascade", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            att_date: attDate,
            day: day,
            from_period_no: fromPeriodNo,
            student_id: studentId,
            checked: nextChecked
          })
        });
        if (!res.ok) throw new Error("Cascade failed");
      } catch (_err) {
        snapshot.forEach(function (item) { item.el.checked = item.prev; });
        refreshAllCountersAndButtons();
      }
      return;
    }

    refreshAllCountersAndButtons();
    try {
      const res = await fetch("/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          att_date: attDate,
          period_code: periodCode,
          student_id: studentId,
          status: nextChecked ? "출석" : "미체크"
        })
      });
      if (!res.ok) throw new Error("Single save failed");
    } catch (_err) {
      cb.checked = !nextChecked;
      refreshAllCountersAndButtons();
    }
  });

  // 담임 화면: 반 전체 출석, 학생별 종일 출석, 모바일 세로 미니칩 클릭 위임
  if (hrRoot) {
    const attDate = hrRoot.getAttribute("data-att-date") || "";
    const day = hrRoot.getAttribute("data-day") || "월";
    const classCode = hrRoot.getAttribute("data-class-code") || "";

    if (hrClassBtn) {
      hrClassBtn.addEventListener("click", async function () {
        const currentlyAll = hrClassBtn.getAttribute("data-all-checked") === "1";
        const targetChecked = !currentlyAll;
        hrClassBtn.disabled = true;

        for (let i = 0; i < hrAllCbs.length; i += 1) {
          hrAllCbs[i].checked = targetChecked;
        }
        refreshAllCountersAndButtons();

        try {
          const res = await fetch("/api/attendance/class-day-bulk", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              att_date: attDate,
              day: day,
              class_code: classCode,
              checked: targetChecked
            })
          });
          if (!res.ok) throw new Error("Bulk failed");
        } catch (_err) {
          window.location.reload();
        } finally {
          hrClassBtn.disabled = false;
        }
      });
    }

    hrRoot.addEventListener("click", async function (event) {
      const pchip = event.target.closest('[data-mobile-pchip="1"]');
      if (pchip) {
        const key = (pchip.getAttribute("data-student-id") || "") + "|" + (pchip.getAttribute("data-period-code") || "");
        const targetCb = hrCbByKey.get(key);
        if (!targetCb) return;
        targetCb.checked = !targetCb.checked;
        targetCb.dispatchEvent(new Event("change", { bubbles: true }));
        return;
      }

      const mDayBtn = event.target.closest('[data-mobile-day-btn="1"]');
      if (mDayBtn) {
        const sid = mDayBtn.getAttribute("data-student-id") || "";
        const targetDayBtn = hrDayBtnBySid.get(sid);
        if (targetDayBtn) targetDayBtn.click();
        return;
      }

      const dayBtn = event.target.closest(".student-day-btn");
      if (dayBtn) {
        const studentId = dayBtn.getAttribute("data-student-id") || "";
        const currentlyAll = dayBtn.getAttribute("data-all-checked") === "1";
        const targetChecked = !currentlyAll;
        const row = dayBtn.closest("tr[data-student-row]");
        dayBtn.disabled = true;

        if (row) {
          row.querySelectorAll('input[data-att-checkbox="1"]').forEach(function (cb) {
            cb.checked = targetChecked;
          });
        }
        refreshAllCountersAndButtons();

        try {
          const res = await fetch("/api/attendance/student-day", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              att_date: attDate,
              day: day,
              student_id: studentId,
              status: targetChecked ? "출석" : "미체크"
            })
          });
          if (!res.ok) throw new Error("Student day failed");
        } catch (_err) {
          window.location.reload();
        } finally {
          dayBtn.disabled = false;
        }
      }
    });
  }

  // 교과 수업별 출석부 화면: 전체 출석 버튼
  if (rosterRoot && rosterAllBtn) {
    const attDate = rosterRoot.getAttribute("data-att-date") || "";
    const lessonId = Number(rosterRoot.getAttribute("data-lesson-id") || "0");

    rosterAllBtn.addEventListener("click", async function () {
      const currentlyAll = rosterAllBtn.getAttribute("data-all-checked") === "1";
      const targetChecked = !currentlyAll;
      rosterAllBtn.disabled = true;

      for (let i = 0; i < rosterAllCbs.length; i += 1) {
        rosterAllCbs[i].checked = targetChecked;
      }
      refreshAllCountersAndButtons();

      try {
        const res = await fetch("/api/attendance/lesson-bulk", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            att_date: attDate,
            lesson_id: lessonId,
            status: targetChecked ? "출석" : "미체크",
            only_unmarked: false
          })
        });
        if (!res.ok) throw new Error("Lesson bulk failed");
      } catch (_err) {
        window.location.reload();
      } finally {
        rosterAllBtn.disabled = false;
      }
    });
  }

  // 모바일 전용 상단 필터 접기/펼치기 바인딩
  document.querySelectorAll('[data-mobile-filter-toggle="1"]').forEach(function (btn) {
    btn.addEventListener("click", function () {
      const collapsed = document.body.classList.toggle("is-mobile-filter-collapsed");
      document.querySelectorAll('[data-mobile-filter-toggle="1"]').forEach(function (other) {
        other.setAttribute("aria-expanded", collapsed ? "false" : "true");
        other.textContent = collapsed ? "필터 ▾" : "필터 ▴";
      });
    });
  });

  hrMobileAllBtns.forEach(function (mAllBtn) {
    mAllBtn.addEventListener("click", function () {
      if (hrClassBtn) hrClassBtn.click();
    });
  });

  // 담임 전용 사유 입력란 바인딩 (중복 POST 방지)
  const reasonInFlight = new Map();

  async function saveReasonForInput(inp) {
    const attDate = inp.getAttribute("data-att-date") || "";
    const studentId = inp.getAttribute("data-student-id") || "";
    const key = attDate + "|" + studentId;
    const lastSaved = inp.getAttribute("data-last-saved") || "";
    const nextVal = inp.value.trim().slice(0, 15);
    inp.value = nextVal;

    if (nextVal === lastSaved) return;
    if (reasonInFlight.get(key) === nextVal) return;

    reasonInFlight.set(key, nextVal);
    try {
      const res = await fetch("/api/attendance/reason", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          att_date: attDate,
          student_id: studentId,
          reason: nextVal
        })
      });
      if (!res.ok) throw new Error("Reason save failed");
      document
        .querySelectorAll(
          'input[data-reason-input="1"][data-att-date="' + attDate + '"][data-student-id="' + studentId + '"]'
        )
        .forEach(function (peer) {
          peer.value = nextVal;
          peer.setAttribute("data-last-saved", nextVal);
        });
      pulseElement(inp);
    } catch (_err) {
      inp.value = lastSaved;
    } finally {
      if (reasonInFlight.get(key) === nextVal) {
        reasonInFlight.delete(key);
      }
    }
  }

  document.querySelectorAll('input[data-reason-input="1"]').forEach(function (inp) {
    inp.setAttribute("data-last-saved", inp.value.trim());
    inp.addEventListener("change", function () { saveReasonForInput(inp); });
    inp.addEventListener("blur", function () { saveReasonForInput(inp); });
    inp.addEventListener("keydown", function (e) {
      if (e.key === "Enter") {
        e.preventDefault();
        inp.blur();
      }
    });
  });

  // 로그아웃 버튼 (PIN 활성화 시)
  const logoutBtn = document.getElementById("nav-logout-btn");
  if (logoutBtn) {
    logoutBtn.addEventListener("click", async function () {
      try {
        await fetch("/api/auth/logout", { method: "POST" });
      } catch (_e) {}
      window.location.href = "/login";
    });
  }

  // 출석 화면(/homeroom, /roster, /admin)에서만 WebSocket 연결
  const needsLiveWs = Boolean(hrRoot || rosterRoot || adminRoot);
  if (needsLiveWs) {
    refreshAllCountersAndButtons();
    connectWebSocket();
  }
})();

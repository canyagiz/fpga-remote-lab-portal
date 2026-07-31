/*
 * The session progress panel shown inside a running lab.
 *
 * The lab page itself is served by the hardware container - c_x_lab_overlay
 * is shared by three boards and is not ours to edit - so this script is
 * injected into that page's HTML by nginx on its way out (see
 * deploy/nginx-fpga-remote-lab.conf.j2). One file, every board, no
 * per-overlay code.
 *
 * It only *displays* progress. Every number it shows was counted
 * server-side from requests that actually reached the board
 * (backend/app/services/objectives.py) - nothing here can advance a
 * criterion, which is the point.
 *
 * Everything lives in a shadow root so the overlay's stylesheet (Bootstrap
 * on some boards, hand-rolled CSS on others) can neither style this panel
 * nor be styled by it.
 */
(function () {
  "use strict";

  var PROGRESS_URL = "/api/labs/session/progress";
  var POLL_MS = 4000;
  // Long enough for the observing proxy to have committed the action it
  // just forwarded, short enough to feel immediate after a click.
  var NUDGE_MS = 600;

  var state = null;
  var host = null;
  var root = null;
  var collapsed = false;
  var pollTimer = null;
  var nudgeTimer = null;

  function build() {
    host = document.createElement("div");
    host.id = "fpga-lab-progress-host";
    host.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:2147483000;";
    root = host.attachShadow({ mode: "open" });
    root.innerHTML =
      "<style>" +
      ":host{all:initial}" +
      "*{box-sizing:border-box;font-family:ui-sans-serif,system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}" +
      ".card{width:320px;background:#ffffff;color:#0f172a;border:1px solid #e2e8f0;" +
      "border-radius:12px;box-shadow:0 10px 30px rgba(15,23,42,.18);overflow:hidden}" +
      ".head{display:flex;align-items:center;gap:8px;padding:10px 12px;cursor:pointer;" +
      "background:#f8fafc;border-bottom:1px solid #e2e8f0}" +
      ".title{font-size:13px;font-weight:600;flex:1}" +
      ".score{font-size:12px;font-weight:600;color:#475569;font-variant-numeric:tabular-nums}" +
      ".chev{font-size:11px;color:#64748b}" +
      ".body{padding:12px}" +
      ".bar{height:6px;border-radius:999px;background:#e2e8f0;overflow:hidden;margin-bottom:10px}" +
      ".fill{height:100%;background:#4f46e5;transition:width .3s ease}" +
      ".fill.done{background:#16a34a}" +
      "ul{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:8px}" +
      "li{display:flex;align-items:flex-start;gap:8px;font-size:12.5px;line-height:1.35}" +
      ".mark{width:16px;height:16px;border-radius:999px;border:1.5px solid #cbd5e1;flex:0 0 auto;" +
      "display:flex;align-items:center;justify-content:center;font-size:10px;color:#fff;margin-top:1px}" +
      "li.done .mark{background:#16a34a;border-color:#16a34a}" +
      "li.done .label{color:#475569;text-decoration:line-through}" +
      ".label{flex:1}" +
      ".count{font-variant-numeric:tabular-nums;color:#64748b;font-size:11.5px;white-space:nowrap}" +
      ".optional{font-size:10.5px;color:#94a3b8;margin-left:4px}" +
      ".alldone{margin-top:10px;padding:8px 10px;border-radius:8px;background:#dcfce7;color:#166534;" +
      "font-size:12px;font-weight:600;text-align:center}" +
      "@media (prefers-color-scheme: dark){" +
      ".card{background:#0f172a;color:#e2e8f0;border-color:#1e293b}" +
      ".head{background:#111c33;border-bottom-color:#1e293b}" +
      ".bar{background:#1e293b}.score,.count,.chev{color:#94a3b8}" +
      ".alldone{background:#14532d;color:#bbf7d0}}" +
      "</style>" +
      '<div class="card">' +
      '<div class="head" part="head"><span class="title">Session objectives</span>' +
      '<span class="score"></span><span class="chev">&#9660;</span></div>' +
      '<div class="body"><div class="bar"><div class="fill"></div></div><ul></ul>' +
      '<div class="alldone" hidden>All objectives complete</div></div>' +
      "</div>";

    root.querySelector(".head").addEventListener("click", function () {
      collapsed = !collapsed;
      root.querySelector(".body").hidden = collapsed;
      root.querySelector(".chev").innerHTML = collapsed ? "&#9650;" : "&#9660;";
    });
    document.body.appendChild(host);
  }

  function render() {
    if (!state || !state.objectives || !state.objectives.length) {
      if (host) host.style.display = "none";
      return;
    }
    if (!host) build();
    host.style.display = "";

    var total = state.required_total;
    var done = state.required_done;
    root.querySelector(".score").textContent = total ? done + " / " + total : "";
    var pct = total ? Math.round((done / total) * 100) : 0;
    var fill = root.querySelector(".fill");
    fill.style.width = pct + "%";
    fill.className = "fill" + (state.all_required_done ? " done" : "");

    var list = root.querySelector("ul");
    list.innerHTML = "";
    state.objectives.forEach(function (item) {
      var li = document.createElement("li");
      li.className = item.done ? "done" : "";
      var mark = document.createElement("span");
      mark.className = "mark";
      mark.innerHTML = item.done ? "&#10003;" : "";
      var label = document.createElement("span");
      label.className = "label";
      label.textContent = item.label;
      if (!item.is_required) {
        var opt = document.createElement("span");
        opt.className = "optional";
        opt.textContent = "(optional)";
        label.appendChild(opt);
      }
      var count = document.createElement("span");
      count.className = "count";
      count.textContent = item.current + "/" + item.target;
      li.appendChild(mark);
      li.appendChild(label);
      li.appendChild(count);
      list.appendChild(li);
    });
    root.querySelector(".alldone").hidden = !state.all_required_done;
  }

  /*
   * Experiments this user's course does not include.
   *
   * Cosmetic on purpose: the request is refused by the observing proxy
   * whether or not the button was ever disabled (see
   * backend/app/routers/hardware_proxy.py). All this does is spare the
   * student pressing something that was always going to fail, and say why.
   *
   * Re-applied on every poll rather than once at startup, because the
   * overlays' own scripts re-enable their buttons freely - the Cyclone
   * page flips bitfile*_button back on when a programming run finishes,
   * so a one-shot disable would survive about four seconds.
   */
  function applyRestrictions() {
    var blocked = (state && state.blocked_experiments) || [];
    for (var i = 0; i < blocked.length; i++) {
      var experiment = blocked[i];
      var note =
        experiment.reason ||
        '"' + experiment.name + '" is not part of your course. Ask your instructor if you need it.';
      for (var j = 0; j < experiment.button_ids.length; j++) {
        var el = document.getElementById(experiment.button_ids[j]);
        if (!el) continue;
        // The carousel arrows exist on every board while the experiment
        // buttons do not, so a missing id is normal, not an error.
        el.disabled = true;
        el.title = note;
        el.style.opacity = "0.45";
        el.style.cursor = "not-allowed";
        el.setAttribute("aria-disabled", "true");
        // Deliberately NOT pointer-events:none. That would stop the click
        // and the hover, and the tooltip above is the only place the
        // reason is written - a greyed-out control nobody can interrogate
        // is exactly the thing that turns into a support e-mail. Clicks
        // are swallowed by guardBlocked() instead.
        el.setAttribute("data-fpga-blocked", note);
      }
    }
  }

  /*
   * Swallow a click on a withheld control and say why.
   *
   * Capture phase on the document, same technique as guardLogout below:
   * it runs before the event reaches the element, which is what lets
   * stopPropagation keep the overlay's inline handler from firing. That
   * matters for the boards whose controls are <a href="javascript:...">,
   * where `disabled` is not a thing the element honours at all.
   */
  function guardBlocked() {
    document.addEventListener(
      "click",
      function (event) {
        var target = event.target;
        var el = target && target.closest ? target.closest("[data-fpga-blocked]") : null;
        if (!el) return;
        event.preventDefault();
        event.stopPropagation();
        window.alert(el.getAttribute("data-fpga-blocked"));
      },
      true
    );
  }

  function refresh() {
    // Same origin as the portal even though the page came from the
    // hardware container, so the session cookie rides along untouched.
    return fetch(PROGRESS_URL, { credentials: "same-origin", cache: "no-store" })
      .then(function (res) {
        if (!res.ok) {
          // 404 means no live session - a lab tab left open after the
          // clock ran out. Nothing to show, and nothing to warn about.
          state = null;
          render();
          return null;
        }
        return res.json();
      })
      .then(function (data) {
        if (data) {
          state = data;
          render();
          // Outside render(), which returns early when the board has no
          // objectives configured - a withheld experiment has to be
          // greyed out on those boards too.
          applyRestrictions();
        }
      })
      .catch(function () {
        /* A dropped poll is not worth telling the student about. */
      });
  }

  function nudge() {
    if (nudgeTimer) clearTimeout(nudgeTimer);
    nudgeTimer = setTimeout(refresh, NUDGE_MS);
  }

  /*
   * Refresh right after the page talks to the board, so a completed
   * inference ticks over immediately instead of on the next poll. Purely
   * cosmetic: the tally itself is kept server-side, and this only decides
   * when we ask for it.
   */
  function watchRequests() {
    try {
      var send = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.send = function () {
        try {
          this.addEventListener("load", function () {
            nudge();
          });
        } catch (e) {
          /* never let instrumentation break the lab page */
        }
        return send.apply(this, arguments);
      };
    } catch (e) {
      /* leave polling as the only refresh path */
    }
  }

  /*
   * "Leave Session" with work still unfinished.
   *
   * The button belongs to the overlay (a <button onclick="logout()"> on
   * Arty, an <a href="javascript:logout()"> on the Cyclone boards), so the
   * listener is registered in the *capture* phase on the document: it runs
   * before the event reaches the button, which is what lets
   * stopPropagation keep the inline handler from firing at all.
   *
   * This asks, it never refuses. A student who wants to leave always can -
   * the confirmation exists so that leaving is a decision rather than an
   * accident.
   */
  function guardLogout() {
    document.addEventListener(
      "click",
      function (event) {
        if (!state || !state.required_total || state.all_required_done) return;
        var target = event.target;
        var button = target && target.closest ? target.closest(".btn-logout") : null;
        if (!button) return;

        event.preventDefault();
        event.stopPropagation();

        var left = state.required_total - state.required_done;
        var message =
          "You still have " +
          left +
          (left === 1 ? " objective" : " objectives") +
          " left in this session:\n\n" +
          state.objectives
            .filter(function (o) {
              return o.is_required && !o.done;
            })
            .map(function (o) {
              return "  - " + o.label + " (" + o.current + "/" + o.target + ")";
            })
            .join("\n") +
          "\n\nLeave anyway? The board will be released and this session will be recorded as incomplete.";

        if (!window.confirm(message)) return;
        if (typeof window.logout === "function") {
          window.logout();
        } else {
          // Fall back to letting the original handler run: step out of the
          // way for one click rather than trapping the user in the lab.
          button.click();
        }
      },
      true
    );
  }

  function start() {
    watchRequests();
    guardLogout();
    guardBlocked();
    refresh();
    pollTimer = setInterval(refresh, POLL_MS);
    // Coming back to the tab is the most likely moment for the panel to be
    // stale, and the cheapest moment to fix it.
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) refresh();
    });
    window.addEventListener("unload", function () {
      if (pollTimer) clearInterval(pollTimer);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();

/*
 * draftsmith chat page (R38).
 *
 * Vanilla JS, no build step, no framework, no third-party code, no external
 * resources. Every piece of dynamic content — chat turns, candidate titles,
 * error messages, deliverable previews — reaches the DOM as a text node via
 * `textContent`, so a hostile model response or a crafted component name is
 * displayed, never parsed as markup. There is no client-side Markdown
 * rendering for the same reason: a preview is shown as plain source text.
 *
 * v1 is request/response with a spinner; there is no streaming. While a stage
 * call is in flight the controls are disabled, and a retryable 502 offers a
 * button that re-sends the identical request (the server rolled the session
 * back, so replaying it is safe — R37).
 *
 * Layout: a stage rail on the left, the work for the current stage in the
 * centre, the interview transcript on the right. The rail and every panel are
 * driven from the session view alone, with one exception: the server sends
 * the candidate list only in SELECTION, so the page keeps the list it was
 * shown and uses it to draw the "Approach" panel once a design exists.
 */

(function () {
  "use strict";

  var DELIVERABLE_PREVIEWABLE = { "architecture.md": true, "cost-estimate.md": true };

  /* Opened without being asked once the files exist: the total is the first
     thing a reader wants to see. */
  var DEFAULT_PREVIEW = "cost-estimate.md";

  var state = {
    sessionId: null,
    stage: null,
    busy: false,
    lastAction: null,
    candidates: null,
    previewing: null,
  };

  function el(id) {
    return document.getElementById(id);
  }

  var ui = {
    newDesign: el("new-design"),
    stages: el("stages"),
    transcript: el("transcript"),
    status: el("status"),
    spinner: el("spinner"),
    spinnerLabel: el("spinner-label"),
    error: el("error"),
    errorMessage: el("error-message"),
    retry: el("retry"),
    interview: el("interview"),
    questionCount: el("question-count"),
    form: el("message-form"),
    messageLabel: el("message-label"),
    message: el("message"),
    send: el("send"),
    candidates: el("candidates"),
    candidateList: el("candidate-list"),
    design: el("design"),
    designTitle: el("design-title"),
    designRegion: el("design-region"),
    designOverview: el("design-overview"),
    designComponents: el("design-components"),
    deliverables: el("deliverables"),
    readyBadge: el("ready-badge"),
    generateRow: el("generate-row"),
    generate: el("generate"),
    downloads: el("downloads"),
    preview: el("preview"),
    approach: el("approach"),
    approachRationale: el("approach-rationale"),
    approachList: el("approach-list"),
  };

  /* ---- tiny DOM helpers: text nodes only ---- */

  function clear(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function show(node, visible) {
    node.hidden = !visible;
  }

  /* ---- transport ---- */

  function sessionPath(suffix) {
    return "/api/sessions/" + encodeURIComponent(state.sessionId) + (suffix || "");
  }

  /* Lowercase hexadecimal of a digest. */
  function hex(buffer) {
    var bytes = new Uint8Array(buffer);
    var text = "";
    for (var i = 0; i < bytes.length; i += 1) {
      text += (bytes[i] < 16 ? "0" : "") + bytes[i].toString(16);
    }
    return text;
  }

  /* Every POST states the SHA-256 of the exact bytes it sends as its body, in
     the x-amz-content-sha256 header; a POST without a body states the digest
     of zero bytes. The server neither needs nor reads the header. The hosted
     demo's edge does: it signs each request to the origin, the payload
     digest is part of what it signs, and for a POST it takes that digest from
     this header. The digest is computed over the same byte array that is then
     handed to fetch, so the two cannot disagree. */
  function withPayloadDigest(options, bytes) {
    if (!window.crypto || !window.crypto.subtle) {
      /* Web Crypto exists only in a secure context: TLS, or a loopback
         address. Say so, instead of sending a POST the edge would refuse. */
      return Promise.reject({
        status: 0,
        code: "no_web_crypto",
        message: "this page needs the Web Crypto API: open it over TLS or on a loopback address",
        retryable: false,
      });
    }
    return window.crypto.subtle.digest("SHA-256", bytes).then(function (digest) {
      options.headers["x-amz-content-sha256"] = hex(digest);
      return options;
    });
  }

  function request(method, path, body) {
    var options = { method: method, headers: { Accept: "application/json" } };
    var bytes = new Uint8Array(0);
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      bytes = new TextEncoder().encode(JSON.stringify(body));
      options.body = bytes;
    }
    var prepared = method === "POST"
      ? withPayloadDigest(options, bytes)
      : Promise.resolve(options);
    return prepared.then(function (ready) {
      return fetch(path, ready);
    }).then(function (response) {
      var contentType = response.headers.get("Content-Type") || "";
      var parsed = contentType.indexOf("application/json") === 0
        ? response.json()
        : Promise.resolve(null);
      return parsed.then(function (payload) {
        if (response.ok) {
          return payload;
        }
        var detail = (payload && payload.error) || {};
        throw {
          status: response.status,
          code: detail.code || "http_error",
          message: detail.message || "request failed",
          retryable: detail.retryable === true,
        };
      });
    });
  }

  /* ---- busy / error presentation ---- */

  function setBusy(busy, label) {
    state.busy = busy;
    show(ui.spinner, busy);
    ui.spinnerLabel.textContent = label || "Working…";
    ui.message.disabled = busy;
    ui.send.disabled = busy;
    ui.generate.disabled = busy;
    ui.newDesign.disabled = busy;
    var buttons = ui.candidateList.querySelectorAll("button");
    for (var i = 0; i < buttons.length; i += 1) {
      buttons[i].disabled = busy;
    }
  }

  function clearError() {
    show(ui.error, false);
    show(ui.retry, false);
    ui.errorMessage.textContent = "";
  }

  function showError(failure) {
    ui.errorMessage.textContent =
      failure.code + " (" + failure.status + "): " + failure.message;
    show(ui.error, true);
    show(ui.retry, failure.retryable === true && state.lastAction !== null);
    /* The error box sits at the top of the centre column; a failure raised
       from further down the page must not happen off screen. */
    ui.error.scrollIntoView({ block: "nearest" });
  }

  function run(action, label) {
    if (state.busy) {
      return;
    }
    state.lastAction = action;
    clearError();
    setBusy(true, label);
    action()
      .then(function (view) {
        setBusy(false);
        if (view) {
          render(view);
        }
      })
      .catch(function (failure) {
        setBusy(false);
        if (failure && failure.code) {
          showError(failure);
        } else {
          showError({ status: 0, code: "network_error", message: String(failure), retryable: true });
        }
      });
  }

  /* ---- actions ---- */

  function startSession() {
    run(function () {
      return request("POST", "/api/sessions");
    }, "Starting the interview…");
  }

  function sendMessage(text) {
    run(function () {
      return request("POST", sessionPath("/messages"), { message: text });
    }, "Thinking about your answer…");
  }

  function selectCandidate(candidateId) {
    run(function () {
      return request("POST", sessionPath("/select"), { candidate_id: candidateId });
    }, "Designing the chosen approach…");
  }

  function generateDeliverables() {
    run(function () {
      return request("POST", sessionPath("/deliverables"));
    }, "Rendering deliverables…");
  }

  function markPreviewing() {
    var items = ui.downloads.querySelectorAll("li");
    for (var i = 0; i < items.length; i += 1) {
      var active = items[i].getAttribute("data-file") === state.previewing;
      items[i].className = active ? "file is-previewing" : "file";
      var button = items[i].querySelector("button");
      if (button) {
        button.textContent = active ? "Previewing" : "Preview";
        button.setAttribute("aria-pressed", active ? "true" : "false");
      }
    }
  }

  function previewDeliverable(name) {
    var askedBy = state.sessionId;
    var url = sessionPath("/deliverables/" + encodeURIComponent(name));
    fetch(url)
      .then(function (response) {
        if (!response.ok) {
          throw new Error("the server answered " + response.status);
        }
        return response.text();
      })
      .then(function (text) {
        if (state.sessionId !== askedBy) {
          /* A new design was started while this was in flight. */
          return;
        }
        /* Plain source text in a <pre>: no Markdown rendering, no markup. */
        ui.preview.textContent = text;
        show(ui.preview, true);
        state.previewing = name;
        markPreviewing();
      })
      .catch(function (failure) {
        showError({
          status: 0,
          code: "preview_failed",
          message: String(failure),
          retryable: false,
        });
      });
  }

  /* ---- rendering ---- */

  /* Which rail step the reader is on. The engine's CANDIDATES and DESIGN
     stages pass inside one request, so the page normally sees only INTERVIEW,
     SELECTION and COMPLETE; the other two are mapped for completeness. */
  function currentStep(view) {
    if (view.stage === "CANDIDATES" || view.stage === "SELECTION") {
      return 1;
    }
    if (view.stage === "DESIGN") {
      return 2;
    }
    if (view.stage === "COMPLETE") {
      return view.deliverables_ready === true ? 3 : 2;
    }
    return 0;
  }

  function renderRail(view) {
    var current = currentStep(view);
    var items = ui.stages.querySelectorAll("li");
    for (var i = 0; i < items.length; i += 1) {
      var done = i < current;
      var here = i === current;
      items[i].className = "step" + (done ? " is-done" : "") + (here ? " is-current" : "");
      if (here) {
        items[i].setAttribute("aria-current", "step");
      } else {
        items[i].removeAttribute("aria-current");
      }
      /* Colour alone must not carry the state: say it for a screen reader. */
      items[i].querySelector(".step-state").textContent = done
        ? " (done)"
        : here ? " (current)" : "";
    }
  }

  function renderTranscript(entries) {
    clear(ui.transcript);
    entries.forEach(function (entry) {
      var item = make("li", "turn turn-" + entry.role);
      item.appendChild(make("span", "role", entry.role === "user" ? "You" : "draftsmith"));
      item.appendChild(make("span", "text", entry.text));
      ui.transcript.appendChild(item);
    });
  }

  function renderInterview(view) {
    var interviewing = view.stage === "INTERVIEW";
    show(ui.interview, interviewing);
    show(ui.form, interviewing);
    ui.messageLabel.textContent = interviewing
      ? view.question || "Your answer"
      : "Your answer";
    if (!interviewing) {
      return;
    }
    var answered = (view.transcript || []).filter(function (entry) {
      return entry.role === "user";
    }).length;
    ui.questionCount.textContent = "Question " + (answered + 1);
    ui.message.value = "";
    ui.message.focus();
  }

  /* One candidate as a card. `onChoose` makes it a choice; `chosenId` (the
     Approach panel) marks the one that was picked and mutes the others. */
  function candidateCard(candidate, onChoose, chosenId) {
    var chosen = chosenId !== undefined && candidate.id === chosenId;
    var muted = chosenId !== undefined && !chosen;
    var card = make("div", "candidate" + (chosen ? " is-chosen" : "") + (muted ? " is-muted" : ""));
    var heading = make("div", "candidate-head");
    heading.appendChild(make("h3", null, candidate.title));
    if (chosen) {
      heading.appendChild(make("span", "chip", "Chosen"));
    }
    card.appendChild(heading);
    card.appendChild(make("p", null, candidate.summary));
    var list = make("ul");
    (candidate.tradeoffs || []).forEach(function (tradeoff) {
      list.appendChild(make("li", null, tradeoff));
    });
    card.appendChild(list);
    if (onChoose) {
      var choose = make("button", null, "Choose this approach");
      choose.type = "button";
      choose.addEventListener("click", function () {
        onChoose(candidate.id);
      });
      card.appendChild(choose);
    }
    return card;
  }

  function renderCandidates(candidates) {
    clear(ui.candidateList);
    if (!candidates || candidates.length === 0) {
      show(ui.candidates, false);
      return;
    }
    candidates.forEach(function (candidate) {
      ui.candidateList.appendChild(candidateCard(candidate, selectCandidate));
    });
    show(ui.candidates, true);
  }

  function renderDesign(design) {
    if (!design) {
      show(ui.design, false);
      return;
    }
    ui.designTitle.textContent = design.title;
    clear(ui.designRegion);
    ui.designRegion.appendChild(make("span", "sr-only", "Region: "));
    ui.designRegion.appendChild(document.createTextNode(design.region));
    ui.designOverview.textContent = design.overview;
    clear(ui.designComponents);
    (design.components || []).forEach(function (component) {
      var row = make("tr");
      var name = make("th", "name", component.name);
      name.setAttribute("scope", "row");
      row.appendChild(name);
      row.appendChild(make("td", "kind", component.kind));
      row.appendChild(make("td", "summary", component.summary));
      ui.designComponents.appendChild(row);
    });
    show(ui.design, true);
  }

  function renderApproach(view) {
    clear(ui.approachList);
    var selection = view.stage === "COMPLETE" ? view.selection : null;
    if (!selection) {
      show(ui.approach, false);
      return;
    }
    ui.approachRationale.textContent = selection.rationale;
    (state.candidates || []).forEach(function (candidate) {
      ui.approachList.appendChild(candidateCard(candidate, null, selection.candidate_id));
    });
    show(ui.approachList, ui.approachList.firstChild !== null);
    show(ui.approach, true);
  }

  function renderDeliverables(view) {
    clear(ui.downloads);
    show(ui.deliverables, view.stage === "COMPLETE" && !!view.design);
    var ready = view.deliverables_ready === true && !!view.deliverables;
    show(ui.readyBadge, ready);
    show(ui.generateRow, !ready);
    if (!ready) {
      show(ui.downloads, false);
      show(ui.preview, false);
      ui.preview.textContent = "";
      state.previewing = null;
      return;
    }
    view.deliverables.forEach(function (name) {
      var item = make("li", "file");
      item.setAttribute("data-file", name);
      item.appendChild(make("span", "file-name", name));
      var actions = make("span", "file-actions");
      var link = make("a", null, "Download");
      link.href = sessionPath("/deliverables/" + encodeURIComponent(name));
      link.setAttribute("download", name);
      link.setAttribute("aria-label", "Download " + name);
      actions.appendChild(link);
      if (DELIVERABLE_PREVIEWABLE[name]) {
        actions.appendChild(document.createTextNode(" · "));
        var button = make("button", "link", "Preview");
        button.type = "button";
        button.setAttribute("aria-label", "Preview " + name);
        button.addEventListener("click", function () {
          previewDeliverable(name);
        });
        actions.appendChild(button);
      }
      item.appendChild(actions);
      ui.downloads.appendChild(item);
    });
    markPreviewing();
    show(ui.downloads, true);
    if (state.previewing === null && view.deliverables.indexOf(DEFAULT_PREVIEW) !== -1) {
      previewDeliverable(DEFAULT_PREVIEW);
    }
  }

  function render(view) {
    if (view.session_id !== state.sessionId) {
      /* A new design: nothing remembered from the last one may leak into it. */
      state.candidates = null;
      state.previewing = null;
    }
    state.sessionId = view.session_id;
    state.stage = view.stage;
    if (view.candidates && view.candidates.length > 0) {
      state.candidates = view.candidates;
    }

    ui.status.textContent = "Stage: " + view.stage;
    renderRail(view);
    renderTranscript(view.transcript || []);
    renderInterview(view);
    renderCandidates(view.stage === "SELECTION" ? view.candidates : null);
    renderDesign(view.stage === "COMPLETE" ? view.design : null);
    renderDeliverables(view);
    renderApproach(view);
  }

  /* ---- wiring ---- */

  ui.form.addEventListener("submit", function (event) {
    event.preventDefault();
    var text = ui.message.value;
    if (!text.trim()) {
      return;
    }
    sendMessage(text);
  });

  ui.generate.addEventListener("click", function () {
    generateDeliverables();
  });

  ui.newDesign.addEventListener("click", function () {
    startSession();
  });

  ui.retry.addEventListener("click", function () {
    var action = state.lastAction;
    if (action) {
      run(action, "Retrying…");
    }
  });

  startSession();
})();

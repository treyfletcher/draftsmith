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
 */

(function () {
  "use strict";

  var DELIVERABLE_PREVIEWABLE = { "architecture.md": true, "cost-estimate.md": true };

  var state = {
    sessionId: null,
    stage: null,
    busy: false,
    lastAction: null,
  };

  function el(id) {
    return document.getElementById(id);
  }

  var ui = {
    transcript: el("transcript"),
    status: el("status"),
    spinner: el("spinner"),
    spinnerLabel: el("spinner-label"),
    error: el("error"),
    errorMessage: el("error-message"),
    retry: el("retry"),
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
    generate: el("generate"),
    downloads: el("downloads"),
    preview: el("preview"),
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

  function request(method, path, body) {
    var options = { method: method, headers: { Accept: "application/json" } };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    return fetch(path, options).then(function (response) {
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

  function previewDeliverable(name) {
    var url = sessionPath("/deliverables/" + encodeURIComponent(name));
    fetch(url)
      .then(function (response) {
        return response.text();
      })
      .then(function (text) {
        /* Plain source text in a <pre>: no Markdown rendering, no markup. */
        ui.preview.textContent = text;
        show(ui.preview, true);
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

  function renderTranscript(entries) {
    clear(ui.transcript);
    entries.forEach(function (entry) {
      var item = make("li", "turn turn-" + entry.role);
      item.appendChild(make("span", "role", entry.role === "user" ? "You" : "draftsmith"));
      item.appendChild(make("span", "text", entry.text));
      ui.transcript.appendChild(item);
    });
  }

  function renderCandidates(candidates) {
    clear(ui.candidateList);
    if (!candidates || candidates.length === 0) {
      show(ui.candidates, false);
      return;
    }
    candidates.forEach(function (candidate) {
      var card = make("div", "candidate");
      card.appendChild(make("h3", null, candidate.title));
      card.appendChild(make("p", null, candidate.summary));
      var list = make("ul");
      (candidate.tradeoffs || []).forEach(function (tradeoff) {
        list.appendChild(make("li", null, tradeoff));
      });
      card.appendChild(list);
      var choose = make("button", null, "Choose this approach");
      choose.type = "button";
      choose.addEventListener("click", function () {
        selectCandidate(candidate.id);
      });
      card.appendChild(choose);
      ui.candidateList.appendChild(card);
    });
    show(ui.candidates, true);
  }

  function renderDesign(design) {
    if (!design) {
      show(ui.design, false);
      return;
    }
    ui.designTitle.textContent = design.title;
    ui.designRegion.textContent = "Region: " + design.region;
    ui.designOverview.textContent = design.overview;
    clear(ui.designComponents);
    (design.components || []).forEach(function (component) {
      var item = make("li");
      item.appendChild(make("span", "name", component.name));
      item.appendChild(document.createTextNode(" "));
      item.appendChild(make("span", "kind", "(" + component.kind + ")"));
      item.appendChild(make("div", "summary", component.summary));
      ui.designComponents.appendChild(item);
    });
    show(ui.design, true);
  }

  function renderDownloads(view) {
    clear(ui.downloads);
    if (!view.deliverables_ready || !view.deliverables) {
      show(ui.downloads, false);
      return;
    }
    view.deliverables.forEach(function (name) {
      var item = make("li");
      var link = make("a", null, name);
      link.href = sessionPath("/deliverables/" + encodeURIComponent(name));
      link.setAttribute("download", name);
      item.appendChild(link);
      if (DELIVERABLE_PREVIEWABLE[name]) {
        var button = make("button", "secondary", "Preview");
        button.type = "button";
        button.addEventListener("click", function () {
          previewDeliverable(name);
        });
        item.appendChild(button);
      }
      ui.downloads.appendChild(item);
    });
    show(ui.downloads, true);
  }

  function render(view) {
    state.sessionId = view.session_id;
    state.stage = view.stage;

    renderTranscript(view.transcript || []);
    ui.status.textContent = "Stage: " + view.stage;

    var interviewing = view.stage === "INTERVIEW";
    show(ui.form, interviewing);
    ui.messageLabel.textContent = interviewing
      ? view.question || "Your answer"
      : "Your answer";
    if (interviewing) {
      ui.message.value = "";
      ui.message.focus();
    }

    renderCandidates(view.stage === "SELECTION" ? view.candidates : null);
    renderDesign(view.stage === "COMPLETE" ? view.design : null);
    renderDownloads(view);
    ui.generate.disabled = view.deliverables_ready === true;
    if (view.deliverables_ready) {
      ui.generate.textContent = "Deliverables ready";
    }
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

  ui.retry.addEventListener("click", function () {
    var action = state.lastAction;
    if (action) {
      run(action, "Retrying…");
    }
  });

  startSession();
})();

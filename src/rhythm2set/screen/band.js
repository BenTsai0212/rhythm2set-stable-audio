"use strict";
/* The band block where a set is made (rhythm2set #6). It polls /set/state and asks the
   /set/ routes with the screen's token; the toolkit's script above it runs unchanged. */
(function () {
  var TOKEN = document.querySelector('meta[name="screen-token"]').getAttribute("content");
  var COLS = [
    { id: "home", name: "Home", how: "from your words", c: "var(--b-home)" },
    /* the captions of the moves come from /set/state (#23), as the set file has them */
    { id: "laid-back", name: "Laid back", how: "", c: "var(--b-laid)" },
    { id: "driving", name: "Driving", how: "", c: "var(--b-drive)" }
  ];
  var PARTS = ["verse", "chorus"];
  var MESSAGE_MS = 8000;
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) { e.className = cls; }
    if (text !== undefined && text !== null) { e.textContent = text; }
    return e;
  }
  function colOf(id) { return COLS.filter(function (c) { return id.indexOf(c.id + "-") === 0; })[0]; }
  function partOf(id) { return id.slice(id.lastIndexOf("-") + 1); }
  function nameOf(id) { return colOf(id).name + " " + partOf(id); }

  var state = null;
  var picked = null;
  var playing = null;
  var message = null;
  var padSeen = null; /* the last press of pad 15 or 16 already shown (#28) */
  var typed = false; /* the tempo field keeps what was typed until the next set (#17) */
  var audio = new Audio();
  audio.addEventListener("ended", function () { playing = null; redraw(); });
  audio.addEventListener("error", function () { if (playing) { playing = null; say("this clip cannot be played"); } });

  /* One failed render must not stop the polling or the buttons (#11). */
  function redraw() {
    try { draw(); } catch (problem) { if (window.console) { console.error("band block:", problem); } }
  }
  function say(text) {
    message = { text: text, until: Date.now() + MESSAGE_MS };
    redraw();
    setTimeout(redraw, MESSAGE_MS + 10);
  }
  function ask(path, body) {
    message = null;
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Screen-Token": TOKEN },
      body: JSON.stringify(body || {})
    }).then(function (response) {
      return response.json().then(function (found) {
        if (!response.ok) { say(found.error || "refused"); return false; }
        state = found;
        heardPad();
        redraw();
        poll(true);
        return true;
      }, function () { say("refused"); return false; });
    }, function () { say("the screen does not answer"); return false; });
  }
  /* Pads 15 and 16 press Play and Reset on the screen's server (#28); a press the page
     has not shown yet is said here, as a button's answer is. */
  function heardPad() {
    var pad = state && state.pad;
    var n = pad ? pad.n : 0;
    if (padSeen !== null && n > padSeen && pad) { say(pad.text); }
    padSeen = n;
  }
  var timer = null;
  function poll(soon) {
    if (timer !== null) { clearTimeout(timer); }
    timer = setTimeout(load, soon ? 300 : state && state.job ? 700 : 2000);
  }
  function load() {
    timer = null;
    fetch("/set/state", { headers: { "X-Screen-Token": TOKEN } }).then(function (response) {
      return response.ok ? response.json() : null;
    }).then(function (found) {
      if (found) { state = found; heardPad(); redraw(); }
    }).catch(function () { /* the next poll tries again */ }).then(function () { poll(false); });
  }

  function hear(id) {
    if (playing === id) {
      audio.pause();
      playing = null;
    } else {
      playing = id;
      audio.src = "/set/audio/" + id + "?token=" + encodeURIComponent(TOKEN) + "&v=" + state.clips[id].version;
      audio.play().catch(function () { /* the error event says why */ });
    }
    redraw();
  }
  /* A click on a ready clip's name launches it in Live; Live's launch quantisation
     decides when (#14). During a performance the engine switches with its notes. */
  function fire(id) {
    if (!state || state.clips[id].state !== "ready") { return; }
    if (!state.live.on) { say("Live is off: start the screen with --live-track"); return; }
    ask("/set/fire", { clip: id });
  }
  function padOf(name) {
    var pad = state.pads && state.pads[name];
    return pad ? " (pad " + pad + ")" : "";
  }
  function liveLine(live) {
    if (!live.on) { return { text: "Live off · add --live-track", err: false }; }
    if (live.sending) { return { text: "sending to Live", err: false }; }
    if (live.reachable === false) { return { text: "Live not connected", err: true, title: live.error }; }
    if (live.error) { return { text: "Live: " + live.error, err: true, title: live.error }; }
    if (live.note) { return { text: live.note, err: false }; }
    return { text: "Live track " + live.track, err: false };
  }
  function pick(id) {
    picked = picked === id ? null : id;
    if (picked) {
      var clip = state.clips[picked];
      $("editwords").value = clip.words || "";
      $("editrange").value = String(Math.round(100 * (clip.strength || 0.85)));
    }
    redraw();
  }

  function button(text, label, onClick, on) {
    var b = el("button", "act" + (on ? " on" : ""), text);
    b.type = "button";
    b.setAttribute("aria-label", label);
    b.addEventListener("click", onClick);
    return b;
  }
  function cell(id) {
    var clip = state.clips[id];
    var part = partOf(id).toUpperCase();
    var live = state.live;
    var box = el("div", "clip bandclip " + clip.state);
    if (clip.state === "ready" && clip.stale) { box.classList.add("stale"); }
    if (picked === id) { box.classList.add("picked"); }
    if (state.playing === id) {
      box.classList.add("at");
      box.style.setProperty("--c", colOf(id).c);
    }
    var name = el("button", "bname");
    name.type = "button";
    var fires = clip.state === "ready" && live.on;
    name.setAttribute("aria-label", fires ? "Play " + nameOf(id) + " in Live" : nameOf(id));
    name.title = fires ? "Play in Live" : nameOf(id);
    name.addEventListener("click", function () { fire(id); });
    name.appendChild(el("i", "tri"));
    var shown = { generating: "GENERATING", retrying: "RETRYING", ready: part }[clip.state] || part + " · empty";
    name.appendChild(el("span", null, shown));
    box.appendChild(name);
    if (clip.state === "ready" && live.on && !live.clips[id]) {
      var mark = el("i", "nolive");
      mark.title = "not in Live";
      box.appendChild(mark);
    }
    if (clip.state === "ready") {
      box.appendChild(button(playing === id ? "stop" : "play", (playing === id ? "Stop " : "Play ") + nameOf(id) + " here", function () { hear(id); }, playing === id));
      box.appendChild(button("edit", "Change " + nameOf(id), function () { pick(id); }, picked === id));
    }
    return box;
  }

  function draw() {
    if (!state) { return; }
    drawLibrary();
    var job = state.job;
    var busy = job !== null;
    if (picked && state.clips[picked].state !== "ready" && !(busy && job.clips.indexOf(picked) >= 0)) { picked = null; }
    if (playing && state.clips[playing].state !== "ready") { audio.pause(); playing = null; }

    var words = $("bandwords");
    if (!words.value && document.activeElement !== words && state.description) { words.value = state.description; }
    var bpm = $("bandbpm");
    var field = state.field;
    if (field && !typed && !busy && document.activeElement !== bpm) {
      bpm.value = String(field.bpm);
      bpm.title = field.live ? "Live's tempo" : "the --bpm option (Live does not answer)";
    }
    var go = $("bandgo");
    go.classList.toggle("busy", busy);
    $("bandled").classList.toggle("on", busy || state.made > 0);
    label();

    $("band").classList.toggle("editing", picked !== null);
    $("bandin").hidden = picked !== null;
    $("bandedit").hidden = picked === null;
    if (picked) {
      var clip = state.clips[picked];
      $("bandedit").style.setProperty("--c", colOf(picked).c);
      $("editname").textContent = nameOf(picked);
      $("editver").textContent = "version " + clip.version + " of " + clip.versions;
      $("editback").disabled = busy || !clip.can_back;
      $("editmake").disabled = busy;
      $("editchg").hidden = !clip.has_strength;
      $("editval").textContent = $("editrange").value;
    }

    var cells = [];
    COLS.forEach(function (col) {
      var head = el("div", "bandhead", col.name);
      head.style.setProperty("--c", col.c);
      var move = state.moves && state.moves[col.id];
      head.appendChild(el("small", null, move ? move.caption : col.how));
      cells.push(head);
    });
    PARTS.forEach(function (part) {
      COLS.forEach(function (col) { cells.push(cell(col.id + "-" + part)); });
    });
    $("bandgrid").replaceChildren.apply($("bandgrid"), cells);

    var info = $("bandinfo");
    var own = message && message.until > Date.now() ? message.text : null;
    var problem = own || state.error || (busy && job.retry) || null;
    info.classList.toggle("err", !!problem);
    info.textContent = problem || state.bars + " bars · " + state.bpm + " bpm · no drums · orange = out of date";
    info.title = problem || "";
    var line = liveLine(state.live);
    $("bandlive").textContent = line.text;
    $("bandlive").title = line.title || line.text;
    $("bandlive").classList.toggle("err", line.err);
    /* Play starts Live at HOME / VERSE, Reset stops it at the start (#24); what the
       band is on keeps coming from the engine. */
    ["bandplay", "bandreset"].forEach(function (id) {
      $(id).disabled = !state.live.on;
      $(id).title = !state.live.on ? "Live is off: start the screen with --live-track" :
        (id === "bandplay" ? "Start Live at Home verse" : "Stop Live and return to the start") +
        padOf(id === "bandplay" ? "play" : "reset");
    });
    var missing = Object.keys(state.live.clips || {}).filter(function (k) { return !state.live.clips[k]; });
    $("bandsend").hidden = !state.live.on || busy || state.live.sending || missing.length === 0;

    var remake = $("bandremake");
    remake.hidden = busy || state.stale.length === 0;
    remake.textContent = "Remake " + state.stale.length + " out of date";
    var note = $("bandnote");
    note.hidden = !remake.hidden;
    var text, colour;
    if (busy) {
      text = job.done + " of " + job.of + " done";
      colour = "var(--b-work)";
    } else if (state.made === state.of) {
      text = "ready";
      colour = "var(--b-ok)";
    } else if (state.made === 0) {
      text = state.of + " clips · about 1 minute";
      colour = "var(--b-work)";
    } else {
      text = state.made + " of " + state.of + " made";
      colour = "var(--b-work)";
    }
    note.lastChild.textContent = text;
    note.style.setProperty("--nc", colour);
  }

  /* Continue while the open set misses clips and the description is the set's own;
     once the description is changed the button makes a new set. */
  function continuing() {
    return !!state && state.can_continue && $("bandwords").value.trim() === state.description;
  }
  function label() {
    if (!state) { return; }
    $("bandgotext").textContent = state.job ? "Working" : continuing() ? "Continue" : state.made > 0 ? "New set" : "Generate";
  }
  /* The same limits as the screen's, checked here so nothing is sent (#17). */
  function tempoProblem(text) {
    var f = state.field;
    var range = "the tempo must be a number from " + f.lowest + " to " + f.highest + " BPM with at most two decimals";
    if (!/^\d{1,3}(\.\d{1,2})?$/.test(text)) { return range; }
    var bpm = Number(text);
    if (bpm < f.lowest || bpm > f.highest) { return range; }
    var seconds = f.bars * 240 / bpm;
    var asked = Math.ceil(Math.round(seconds * 1e6) / 1e6);
    if (asked < f.seconds[0] || asked > f.seconds[1]) {
      return f.bars + " bars at " + bpm + " BPM last " + seconds.toFixed(1) + " s, but the API takes " +
        f.seconds[0] + " to " + f.seconds[1] + " s: choose another tempo";
    }
    return null;
  }
  $("bandgo").addEventListener("click", function () {
    if (!state || state.job) { return; }
    if (continuing()) { ask("/set/continue", {}); return; }
    var tempo = $("bandbpm").value.trim();
    var problem = state.field ? tempoProblem(tempo) : null;
    if (problem) { say(problem + "; nothing was sent"); return; }
    var body = { description: $("bandwords").value };
    if (state.field) { body.tempo = tempo; }
    ask("/set/new", body).then(function (done) { if (done) { typed = false; } });
  });
  $("bandbpm").addEventListener("input", function () { typed = true; });
  $("bandbpm").addEventListener("keydown", function (event) {
    if (event.key === "Enter") { $("bandgo").click(); }
    event.stopPropagation();
  });
  $("bandwords").addEventListener("input", label);
  $("bandwords").addEventListener("keydown", function (event) {
    if (event.key === "Enter") { $("bandgo").click(); }
    event.stopPropagation();
  });
  $("editwords").addEventListener("keydown", function (event) {
    if (event.key === "Enter") { $("editmake").click(); }
    event.stopPropagation();
  });
  $("editrange").addEventListener("input", function () { $("editval").textContent = $("editrange").value; });
  $("editmake").addEventListener("click", function () {
    if (!picked) { return; }
    var body = { clip: picked, words: $("editwords").value };
    if (state.clips[picked].has_strength) { body.strength = Number($("editrange").value) / 100; }
    ask("/set/again", body);
  });
  $("editback").addEventListener("click", function () { if (picked) { ask("/set/previous", { clip: picked }); } });
  $("editdone").addEventListener("click", function () { picked = null; redraw(); });
  $("bandremake").addEventListener("click", function () { ask("/set/remake", {}); });
  $("bandsend").addEventListener("click", function () { ask("/set/live", {}); });
  $("bandplay").addEventListener("click", function () { ask("/set/play", {}); });
  $("bandreset").addEventListener("click", function () {
    ask("/set/reset", {}).then(function (done) { if (done && state.live.note) { say(state.live.note); } });
  });

  /* The LIBRARY tab (#27). Its button sits among the toolkit's tabs, whose script
     runs first on every click and key: here the library page is shown over them or
     hidden again. */
  var TOOLKIT_PAGES = ["play", "pads", "live"];
  var shown = null; /* the set whose whole description is shown */
  function library(on) {
    $("page-library").hidden = !on;
    if (on) { TOOLKIT_PAGES.forEach(function (name) { $("page-" + name).hidden = true; }); }
    document.querySelectorAll(".tabs button").forEach(function (b) {
      var mine = b.getAttribute("data-page") === "library";
      if (on || mine) { b.setAttribute("aria-selected", on && mine ? "true" : "false"); }
    });
    if (on) { redraw(); }
  }
  document.querySelectorAll(".tabs button").forEach(function (b) {
    b.addEventListener("click", function () { library(b.getAttribute("data-page") === "library"); });
  });
  document.addEventListener("keydown", function (event) {
    if (event.altKey || event.ctrlKey || event.metaKey) { return; }
    if (event.key === "4") { library(true); }
    else if (["1", "2", "3"].indexOf(event.key) >= 0) { library(false); }
  });
  function ago(text) {
    var when = new Date(text);
    var minutes = Math.round((Date.now() - when.getTime()) / 60000);
    if (!isFinite(minutes)) { return ""; }
    if (minutes < 1) { return "just now"; }
    if (minutes < 60) { return minutes + " min ago"; }
    if (minutes < 24 * 60) { return Math.round(minutes / 60) + " h ago"; }
    return when.toLocaleDateString();
  }
  function row(set, busy) {
    var box = el("div", "librow" + (set.open ? " open" : "") + (shown === set.id ? " shown" : ""));
    box.setAttribute("role", "listitem");
    var line = el("div", "libline");
    var name = el("button", "libname");
    name.type = "button";
    name.title = set.description;
    name.setAttribute("aria-expanded", shown === set.id ? "true" : "false");
    name.addEventListener("click", function () { shown = shown === set.id ? null : set.id; redraw(); });
    name.appendChild(el("i", "tri"));
    name.appendChild(el("span", null, set.name));
    line.appendChild(name);
    line.appendChild(el("span", "libbpm", set.bpm + " bpm"));
    var used = el("span", "libused", ago(set.used));
    used.title = "last used " + new Date(set.used).toLocaleString();
    line.appendChild(used);
    var pin = button(set.pinned ? "pinned" : "pin", (set.pinned ? "Unpin " : "Pin ") + set.name, function () {
      ask("/set/pin", { set: set.id, pinned: !set.pinned });
    }, set.pinned);
    pin.classList.add("libpin");
    pin.setAttribute("aria-pressed", set.pinned ? "true" : "false");
    pin.title = set.pinned ? "Pinned: never put away" : "Pin: never put away";
    line.appendChild(pin);
    if (set.open) {
      line.appendChild(el("span", "libtag", "open"));
    } else {
      var open = button("Open", "Open " + set.name, function () { openSet(set); });
      open.classList.add("libopen");
      open.disabled = busy;
      open.title = busy ? "a set is being made; wait until it is done" : "Open this set again (no generation)";
      line.appendChild(open);
    }
    box.appendChild(line);
    if (shown === set.id) {
      box.appendChild(el("div", "libmore", set.description + " · " + set.bars + " bars · " + set.bpm + " bpm"));
    }
    return box;
  }
  function openSet(set) {
    if (!state || state.job) { return; }
    ask("/set/open", { set: set.id }).then(function (done) {
      if (!done) { return; }
      $("bandwords").value = state.description; /* Continue and New set follow the open set */
      picked = null;
      if (playing) { audio.pause(); playing = null; }
      if (state.live.note) { say(state.live.note); }
    });
  }
  function drawLibrary() {
    var sets = state.library || [];
    var busy = state.job !== null;
    var rows = sets.map(function (set) { return row(set, busy); });
    if (rows.length === 0) { rows = [el("p", "note", "No sets yet: describe the music on the Play page and generate.")]; }
    $("librows").replaceChildren.apply($("librows"), rows);
    $("libkeep").textContent = "the open set, pinned sets and the " + state.keep + " last used are kept · older ones move to old/";
    var note = $("libnote");
    var own = message && message.until > Date.now() ? message.text : null;
    note.textContent = own || state.error || "";
    note.classList.toggle("err", !!(own || state.error) && own !== (state.live && state.live.note));
  }
  load();
})();

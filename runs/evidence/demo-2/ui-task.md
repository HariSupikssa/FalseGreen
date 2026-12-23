Create exactly one new file: dashboard/index.html. Change nothing else and do not run anything.

It is a single self-contained page (inline CSS and vanilla JS, no libraries, no external requests, no build) that replays one FalseGreen night-crew run from its real log.

DATA
- Run name comes from ?run=, default demo-2. Accept only /^[\w-]+$/. A <select> offers demo-2, demo-1, night-1, night-2 and reloads the page with the choice.
- fetch(`runs/evidence/${run}/run.log`): one JSON object per line; skip malformed lines. fetch(`runs/evidence/${run}/morning-report.md`): optional, may be 404.
- Every event has ts (ISO, either ...Z or ...+00:00) and event. Sort by ts, stable. Event types:
  night_start{runId}; start{mutants}; baseline_passed{sites}; mutant{key,status:"KILLED"|"SURVIVED",operator,replacement,line,secs,mutants:{KILLED,SURVIVED,UNEXECUTED}};
  resume{reclaimed,mutants} = the process was killed and restarted; sweep_done{remaining}; triage{key,verdict:"killable"|"equivalent"|"needs_human"};
  candidate{key,number,status:"ACCEPTED"|"REJECTED",reasons[],stages{original,mutant,repeats[],full}}; author{key,attempt,verdict}; gate{patches,gate}; night_done{}; shift_done{hours}.

STATE: write a pure function that computes the whole view from the events with time <= t. Expose:
- window.duration = ms from first to last event; window.seek(ms) renders that moment synchronously; window.ready = true once data is loaded and seek(0) has run.
- Play/Pause button, speed select (1x, 4x, 16x, 60x), and a range slider, all built on seek.

LAYOUT: exactly fits a 1280x720 viewport with no page scrollbar, dark theme (background #0d1117, panels #161b22, borders #30363d, text #e6edf3), system-ui for UI and ui-monospace for logs, minimum text 13px. Responsive below 900px: panels stack and the page may scroll.
1. Header: "FalseGreen", tagline "Your tests passed. But would they have caught the bug?", run select, the current event time in UTC.
2. Pipeline: six boxes in a row, Scout, Triage, Author, Verifier, Gate, Reporter, with small captions (Docker sweep, Omega agent, Tirion, Docker proof, SonarQube, Omega agent). The box for the latest event is highlighted (mutant/start/resume/baseline_passed/sweep_done -> Scout, triage -> Triage, author -> Author, candidate -> Verifier, gate -> Gate, night_done/shift_done -> Reporter).
3. Four big counters: Bugs planted (mutants run so far), Caught by existing tests (KILLED), Blind spots found (SURVIVED), Fixed by a new test (distinct keys with an ACCEPTED candidate).
4. Left panel "Every planted bug": one small square per mutant event in order; green #3fb950 KILLED, amber #d29922 SURVIVED, and an amber one turns blue #58a6ff once its key has an ACCEPTED candidate. Each square has a title with operator, replacement and line. Include a text legend, so color is not the only cue. Squares shrink when there are more than 100 so 317 fit.
5. Below it, panel "Latest blind spot": operator, replacement and line of the most recent SURVIVED mutant, its triage verdict, and the proof from its latest candidate as text such as "original: passed, mutant: failed, 3 repeats: passed, full suite: passed". Empty state: "None found yet".
6. Right panel "Live log": last ~16 events up to t as "HH:MM:SS  event  details" in monospace, one line each with ellipsis, newest at the bottom, SURVIVED amber, resume red, ACCEPTED green.
7. For 20 seconds of log time after a resume event show a red banner: "Process killed. Restarted and resumed: N unfinished job(s) reclaimed, finished work not repeated."
8. From the night_done event on, if the report loaded, the right panel changes to "Morning report" and shows the report text in a <pre> that wraps and scrolls inside the panel.

RULES: put log and report text in the page only with textContent, never innerHTML. If the log cannot be loaded show a clear message. Label all controls for accessibility. No claims in the UI that are not computed from the log.

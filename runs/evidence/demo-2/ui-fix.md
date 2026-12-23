Edit only dashboard/index.html. Do not run anything. Fix exactly these review findings:
1. Log details for "start" and "resume" print "[object Object]": data.mutants is an object like {"KILLED":8,"UNEXECUTED":9}. Print it as "KILLED 8, UNEXECUTED 9" (empty object: print nothing).
2. proofText prints "undefined" when a rejected candidate has missing stages (stages may be {} or contain only original and mutant). List only the stages that exist; if there are none, show "rejected before running: " plus the first reason.
3. Squares are too small when there are few. Use 34px up to 60 mutants, 20px up to 100, 14px up to 200, 11px above that.
4. The timeline slider must fill the free width of the footer: its label needs flex: 1.
5. Put the panel legend at the bottom of the "Every planted bug" panel.

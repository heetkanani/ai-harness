---
name: review
description: Checks code for bugs. Use when the user asks to review or check a code file.
---
1. Read the whole file with read_file. Never review a file you have not read.
2. Look for real bugs only: wrong results, crashes, and missing checks of the input.
   Do not comment on style.
3. Answer with one line per bug, the most serious first, in this form:
   `line N: what goes wrong, and an input that shows it`
4. If there are no bugs, say "No bugs found."
5. Do not change the file. End by asking if you should fix the bugs.

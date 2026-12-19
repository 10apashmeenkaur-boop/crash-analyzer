crashcat 

A Python 3.11+ command-line tool that parses, groups, stores and ranks crash reports across weekly files. It uses only the standard library (sqlite3, argparse). 

Tested on Windows 11 with Python 3.14.5rc1 [and 3.12.x, add this line only if you ran the tests on 3.12]. 

Demo video: <PASTE LINK HERE> 

Prerequisites 

Python 3.11 or newer (python.org; tick "Add Python to PATH" when installing) 

Git 

Setup (Windows PowerShell) 

git clone <repo-url> 
cd crash-categoriser 
 
python -m venv .venv 
.\.venv\Scripts\Activate.ps1 
pip install -e ".[dev]" 

If PowerShell blocks Activate.ps1, run Set-ExecutionPolicy -Scope Process Bypass and try again, or use ..venv\Scripts\activate.bat in Command Prompt. 

Create a data folder and copy the five dataset files into it (data/ is not in the repository): 

mkdir data 
 
data\reports-week1.txt 
data\reports-week2.txt 
data\reports-week3.txt 
data\reports-week4.txt 
data\labelled-sample.txt 

Usage 

Process the weekly files in order. Each import prints a file summary (added, duplicates, invalid), the number of issues per status, and the ranked issue list. 

crashcat reset 
crashcat import data\reports-week1.txt 
crashcat import data\reports-week2.txt 
crashcat import data\reports-week3.txt 
crashcat import data\reports-week4.txt 

Look at the results: 

crashcat issues              (top 20; add --all for every issue) 
crashcat show ISS-0005       (title, status, stats, example stack trace) 
crashcat show ISS-0007 
crashcat reports ISS-0036 --limit 5 

If crashcat is not recognised, the virtual environment is not active, or you can use python -m crashcat instead. 

Database 

State is saved in crashcat.db in the current folder, so it survives restarts. 

--db <path> before a command uses another database file, for example crashcat --db other.db issues. 

Run crashcat reset before importing a different app's data. It clears the issues, seen report IDs and the inferred app package. 

Tests, evaluation and benchmarks 

python -m pytest 
python eval\eval_grouping.py 
python eval\eval_grouping.py --holdout --seed 42 
python eval\perturbation_report.py 
python eval\integrity_check.py 
python <PATH TO BENCHMARK SCRIPT> 

eval_grouping.py, integrity_check.py and the accuracy test need data\labelled-sample.txt and the weekly files in `data`. [If the accuracy test skips when the file is missing, say so here.] 

Assumptions 

Valid report: has a === report <ID> === header with a non-empty ID, a real ISO-8601 time, non-empty release and device, crashed of yes or no, and a non-empty stack trace that is not an HTML error page. user is optional and shown as -. 

Duplicate: a valid report whose ID was already imported, in this file or an earlier one. The first valid copy wins. Invalid copies never mark an ID as seen. 

Present in a file: an issue is present only if it has at least one valid, non-duplicate report in that file. Re-importing a file adds nothing and changes no status. 

Previous file: statuses (new, ongoing, back, quiet) follow the order files were imported, not their names. 

App code: the app's package is inferred from the first 500 valid reports, never hard-coded. 

Ranking: distinct users in the latest file first, then crashed reports, total reports and cumulative users. Quiet issues rank last. 

How I used AI tools 

I built this project using the Antigravity coding agent for the code. I planned the overall approach, broke the work into smaller steps and gave the agent instructions for each stage. I used AI to write the architecture, evaluation, implementation, and documentation. 

I ran the tests and evaluation scripts myself and checked whether the results were reasonable and consistent . I caught a few issues along the way, including a real refactor being incorrectly split into two separate issues, incorrect numbers in my design notes, and a word count that didn't match the actual documentation. 

I also evaluated different approaches and decided which ones to keep or reject based on their results. I rejected weighted similarity because it was causing incorrect matches. 

Overall, AI helped with a significant part of the coding and writing, while I handled the planning, direction, testing, validation and most of the  technical decisions. 
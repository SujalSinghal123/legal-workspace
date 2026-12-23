# Legal Workspace (work in progress)
Python 3.10+, FastAPI, SQLite (one file, transactional).

    python -m venv .venv
    .venv\Scripts\activate          (Linux/Mac: source .venv/bin/activate)
    pip install -r requirements.txt
    python app.py seed              (also resets everything)
    uvicorn app:app --reload        -> http://127.0.0.1:8000/docs
    python -m pytest -q

Test logins (password demo123): maya@mehtarao.example, arjun@mehtarao.example,
nisha@mehtarao.example, kabir@reviewer.example, leena@iyermenon.example.
In /docs, send the header `authorization: Bearer <token from /login>`.

## Done
UI at http://127.0.0.1:8000. Permissions, roles, single-use 24h invites, encrypted upload/folders/move/preview,
autosave, live sync and presence (1.5 s polling), offline text kept in tab, conflict choice, comments,
DOCX import/export (headings, lists, **bold**, *italic*, Hindi), review table with corrections,
branches, history compare/restore (also used as undo), 3-way merge, partner approval, demo AI states and case context.

## Not done / partial
Comments are per branch; a changed quoted passage is marked unresolved. Bold/italic shown as ** and * marks.
Invites work only for seeded accounts. Undo reverts the last save on the branch (History).
Edit timing: about 1.2 s (one run, headless Chromium, two sessions on one machine, from typing until the other page showed it; polling 1.5 s, so expect up to about 3 s).

## Limitations
The local encryption key sits in data/secret.key. Merge is per paragraph.

## Help used
AI assistant (Claude) for code; FastAPI, cryptography, python-docx libraries.

## Repeat the assignment checks
`python app.py seed`, then `python -m pytest -q` (includes a simulated failure during merge).
For restart recovery: save, stop uvicorn with Ctrl+C, start it again and open History.

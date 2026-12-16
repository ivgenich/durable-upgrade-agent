"""Live checks (b) and (c) of ROADMAP 0b, at $0: the real GitHub App and real GitHub, a scripted model.

(b) a `/ddra approve <hash>` comment reaches the service as an `issue_comment` webhook while the App has only
    Issues: read, and the run pushes.
(c) the publisher's retry after a write whose answer it never saw: it reads the branch's activity log before it
    writes again, and a write that landed is found by its trailer, never written twice.

Run it with scripts/live_checks_bc.sh; the target and every GitHub write it makes are listed there.
"""

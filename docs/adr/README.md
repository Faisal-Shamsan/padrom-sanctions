# Architecture Decision Records

One file per decision, numbered in order. A record is never rewritten after it
is accepted: a later decision supersedes it in a new record.

**Note, 2026-12-13.** The project started as an internship proof of concept and
is now being prepared for production use. ADRs 0001–0008 were written for the
PoC. Their "PoC constraints" and "acceptable for a PoC" remarks are kept as
written, but they are no longer a reason in themselves. The infrastructure rule
now reads: one host, Docker Compose, PostgreSQL; anything more needs an ADR
(CLAUDE.md rule 5). Where an ADR accepted a limit only "for a PoC" (no
authentication, manual list sync, no scheduler), that limit is on the
production to-do list and gets its own ADR when it is addressed.

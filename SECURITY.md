# Security Policy

## Reporting a Vulnerability

Please report security vulnerabilities privately via GitHub Security Advisories or by contacting the repository maintainer directly. Do not open public issues for unpatched security vulnerabilities.

## Scope & Threat Model

RetryWitness is an offline-first CLI and static browser toolkit:
- **No arbitrary code execution:** Scenarios and witnesses are pure JSON data; RetryWitness never executes user-supplied Python, JavaScript, shell commands, or SQL.
- **Strict canonical JSON:** Duplicate keys, non-finite floats, unsafe integers, and prototype-sensitive keys are rejected.
- **Static browser runtime:** Runs 100% locally in a Web Worker with a strict Content Security Policy (`default-src 'self'`).

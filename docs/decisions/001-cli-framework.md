# ADR-001: Click + Rich for CLI

**Date**: 2026-03-19
**Status**: Accepted

## Context

The project needs a CLI framework for the `agent-lab` command. Options considered:
argparse (stdlib), Click, Typer. The CLI has multiple subcommands (run, solo, auto,
manage, explore, validate, init, metrics, replay, web, worker) with varied argument patterns.

## Decision

Use Click for command dispatch and Rich for terminal output. Click provides
declarative subcommand composition and built-in help generation. Rich provides
panels, tables, and color without manual ANSI escape handling.

## Consequences

- Typer was not chosen because it requires Python 3.10+ for full type-hint features; this project targets 3.9+
- argparse was not chosen because nested subcommand groups are verbose to maintain
- Rich is a runtime dependency (not dev-only), adding ~2MB to install size
- All user-facing output goes through `display.py` using Rich; agent subprocess output stays as plain text

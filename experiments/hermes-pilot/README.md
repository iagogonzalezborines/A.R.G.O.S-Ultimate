# Isolated ARGOS / Hermes pilot — source snapshot

Source and reviewed evidence exported from the separate local pilot on 2026-11-05. This directory does not replace, migrate or activate the operational ARGOS runtime in `src/argos`.

The desktop pilot brings conversation, live agent activity, projects, files, window controls, and 3D previews into one workspace. The floating presence responds to listening, work, and speech. Its shortcut bar opens Projects, Notes, Agents, and text input. The interrupt control stops speech while background work continues. Sources are versioned separately from the installation under `~/.local/share/argos-hermes-pilot`.

**2026-11-06: Block B is implemented and enabled in the local pilot after the verified Stage A repair.** Native Projects/Kanban, reviewed folder scope, persistent briefs and isolated Engineering are connected through the existing Broker. C–D remain pending. The signed Firefox extension is still on the other computer; local CPU latency is not an acceptance gate for this development machine. The original November 5 reports remain historical evidence.

- [Current Block B integration, tests and limitations](reports/block-b-2026-11-06.md)
- [Working experimental adaptive network and measured runtime comparison](reports/adaptive-network-2026-11-06.md) — isolated lab, not promoted; Hermes remains replaceable.
- [Selective home-machine setup](adaptive/SETUP.md) and [capability catalogue](adaptive/CATALOGUE.md).
- [Earlier adaptive network proposal](reports/adaptive-network-plan-2026-11-06.md) — historical plan; implementation results are linked above.
- [Restoration and Stage A verification](reports/restoration-2026-11-06.md)
- [November 5 Stage A recovery blocker](reports/project-intelligence-stage-a-recovery.md)
- [Original Stage A evidence](reports/project-intelligence-stage-a.md)
- [Project intelligence architecture](reports/project-intelligence-proposal.md)
- [Pilot implementation history](reports/M1-pilot.md)
- [Local installation notes](LOCAL-NOTES.md)
- [File provenance and hashes](snapshot-manifest.json)

## Codex model roles

ARGOS opens in **Sol 6.2 · Auto**. It uses low effort for short conversational and visual questions, medium for ordinary work, and Ultra for deeper analysis and engineering. **Ultra** and **Fast · Luna** remain available from the circle menu. Changing effort keeps the current Sol thread. Changing the model seeds a fresh thread from the existing Hermes conversation. Project Engineering and reviewed self-updates use Sol 6.2 Ultra.

Presence checks and complete panel commands run locally. Try “show my projects,” “open my notes,” “show my diagrams,” or “open the workspace browser.” ARGOS receives the current panel IDs and kinds on each turn. For visual feedback, ask “look at your interface,” “look at my screen,” “look at monitor 2,” or “look at all screens.” ARGOS attaches the requested live image to that turn and uses the compositor's current focus for “my screen.”

If Codex reports a subscription usage limit, the workspace shows the reset time when supplied. **Retry Codex** checks the account without resubmitting a turn or spending a reset. **Open ChatGPT** opens the browser with a blank handoff. Use any plan available to that browser session. Local controls and existing project tasks keep their own lifecycles.

For a Fish installation, ARGOS can warm an installed local Pocket voice, with the existing Qwen voice as a secondary option. When Fish fails, the local voice can speak the current segment if Fish supplied no audio and the local engine is ready. A partially delivered segment remains available as text. New segments use the local engine after it is ready. The workspace shows the active voice engine.

Say “Argos” on its own for a short “Sir.” from the local voice cache. Say “Argos, show my projects” in one breath to go straight to the request. The cache holds only that fixed Fish phrase. On CPU, recognition uses the installed Whisper Small model with a short context for short inputs and one multilingual encoder pass. A failed recognizer can restart without replaying the microphone input or restarting Codex.

### Project notes and editor

Open **Obsidian notes** in the workspace, or choose **Project notes** from a registered project. The editor works with the same Markdown files as Obsidian. On first use in the Obsidian app, choose **Open in Obsidian**, copy the vault path, and add it with **Open folder as vault**. ARGOS checks the saved revision before writing. **Open in VS Code** opens the selected project folder in its own editor window. **Artifacts** browses registered models and diagrams and opens them in the existing workspace viewers.

The optional local `ui-workbench/private/owner-profile.json` can hold `location`, `interests`, `project_interests`, `computer`, and a dated `age_at_setup` with `profile_date`. Set it to mode `0600`. The active profile provides context to the configured Codex conversation. Keep it outside Git.

### Connect Codex to the running ARGOS desktop

Register the local MCP server once with the Codex CLI. Open a new Codex session to load it.

```sh
codex mcp add argos -- /usr/bin/python3 "$HOME/.local/share/argos-hermes-pilot/checks/workspace_mcp.py" --companion
```

In Codex, ask “Find the current design in ARGOS, show it, switch to the top view and describe it.” The `argos` tool can inspect panels and displays, find registered models, present STEP/STL/GLB files from allowed roots, move a panel and read a model viewport image. Presentation waits for the Electron viewer to acknowledge loading. Inspect again if a layout changes. Host window discovery, focus and placement use observed window identities and physical output names. ARGOS uses existing semantic actions for supported applications. A window without accessible controls may still be movable. The host integration on Hyprland does not provide universal keyboard or mouse input. To remove this connection, run `codex mcp remove argos`.

## Reviewing a voice session

Run `~/.local/share/argos-hermes-pilot/bin/argos-hermes --review-session` to read timing, tool receipts and explicit feedback from the installed pilot. It works while ARGOS is listening. The default period starts at the latest diagnostic marker, or at local midnight if there is no marker. For a particular interval use `checks/session_review.py --since <ISO-time> --until <ISO-time>` with Python. Add `--save` to the script to write a private report. Source readings and audio playback have separate timestamps. The report marks missing evidence and keeps user utterances and camera images out of the export.

## Layout

| Directory | Contents |
|---|---|
| `ui-workbench/` | Desktop shell, presentation host, voice/workspace/file adapters and QA source |
| `ui-workbench/dist/` | Handwritten HTML/CSS/JavaScript used by this pilot; included despite the historical directory name |
| `checks/` | Native integration probes and voice/personality contract sources |
| `maintenance/` | Existing isolated candidate, review, install and rollback controller sources |
| `integrations/firefox-media/` | Readable ARGOS Media Bridge 0.1.4 source; signing/install state is not exported |
| `project-intelligence/` | Disposable Stage A harnesses, synthetic fixtures, sanitized evidence, original proposal and tested upstream patch |
| `projects/` | Thin native project adapter, fixed worker scope and explicit Block B checks |
| `adaptive/` | Opt-in native capabilities, local model client, DAG/Canvas, checks and setup catalogue |
| `config-templates/` | Nonsecret configuration and first-party plugin templates; not active runtime state |
| `voice-tests/` | Audition harnesses, selected-voice metadata, public reference provenance and dependency lock; no audio or model weights |

## Restoration boundary

The source installer `scripts/prepare_hermes_pilot.py` (at the repository root) materializes a separate installation and preserves local configuration and edits. It does not download dependencies/models, authenticate or launch the app. Current runtime paths come from controller-owned `installation.json`; historical evidence retains its original paths. Do not run proof setup scripts directly from this checkout against an existing installation: they provision disposable stores and derive isolated credentials deliberately. Read the scope in their reports first.

Restore into a separate pilot root after reviewing the local notes and paths. Obtain Hermes from `https://github.com/NousResearch/hermes-agent.git` at commit `0073fa98cfcf61c066a919df4b336924720f8463`, then reproduce the pinned tool/dependency environments described in the reports. The streaming speech adapter additionally requires its pinned external engine and local Qwen/Whisper models. Voice reference metadata records the public Peter source revision without redistributing its audio. Authentication must be established separately in the isolated homes.

Credentials, native session/memory/task databases, browser profiles, private worker journals, raw conversation/agent logs, audio/video, screenshots, models, executables, environments, caches and vendor checkouts are excluded. Historical reports may reference local measurements/media that are not part of this source export; those references are not installation requirements or claims of new verification.

No app launch, installation, model inference or vendor patch application occurs by checking out this snapshot. The Stage A harness scripts are retained as experimental test controllers, not a new runtime or scheduler.

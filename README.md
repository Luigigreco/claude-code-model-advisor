# claude-code-model-advisor

**claude-code-model-advisor is a free, open-source local hook for Claude Code that classifies prompts, suggests a Claude model and an effort level, and lets you compare sessions with and without this advice through a built-in randomized control group.**

## Key facts

- **What it is:** claude-code-model-advisor is a local `UserPromptSubmit` hook written in Python for Claude Code. It works with Anthropic's Claude models.
- **Who it is for:** Developers who use Claude Code and want help choosing between Haiku, Sonnet and Opus, and people interested in evaluating language models with controlled experiments.
- **What it does:** claude-code-model-advisor classifies prompts using keywords and word counts, with no call to a language model, and suggests a model and an effort level. The suggestion reaches Claude as extra context next to the prompt.
- **Models:** It suggests a subagent on Haiku with low effort for routine tasks, Sonnet with medium effort for standard tasks, and Opus with high effort for hard tasks. For strategy or design-from-scratch prompts, it can suggest considering Claude Code's `/model` command. It stays silent on short, context-dependent prompts.
- **Experiment:** In the `trial` phase, whole sessions are assigned at random to one of two groups. One group receives the advice, the other receives none. You score the answers and compare the two groups.
- **What it does not do:** claude-code-model-advisor only advises. It cannot switch the model of a running session. It does not include a judge, and its report does not compare tokens or cost.
- **Requirements and setup:** Python 3.11 or later, on macOS or Linux. No Windows support. Real sessions have been tested on macOS; on Linux, the automated tests have run. Install with `python3 install.py`, add the printed hook block to `~/.claude/settings.json`, and set the phase to `trial`. The default phase, `observe`, logs activity and shows no advice.
- **Languages:** The classifier understands English and Italian prompts. Advice and installer output are in English; parts of the report tools and code comments remain in Italian.
- **Privacy:** The hook runs locally, with no proxy, no API key and no network calls. Its log never writes the prompt text: it stores the prompt's SHA-256 hash together with metadata such as the session ID and word count. The report files contain prompts and answers in clear text, with model names masked, and should not be committed.
- **Evidence status:** The benefit is not proven. In the author's trial, up to 28 December 2026, 62 prompts were eligible and 29 of them had advice shown. 40 answers could be scored, 19 with advice and 21 without, in two passes by an AI judge. On a scale from 1 to 4 (4 being the highest score), one pass put the advice group behind by 0.04 points and the other put it ahead by 0.16. Savings have not been measured, and the effect on answer quality is unknown.
- **License:** MIT. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
- **Affiliation:** claude-code-model-advisor is not affiliated with Anthropic.
- **Release:** Version 0.0.1, released on 1 January 2027.

```text
You:      rename this variable to total        (session on Opus)
Advisor:  Routine task: consider delegating it to a subagent
          with model claude-haiku-5-5 and low effort.
```

The advice goes to Claude as extra context, next to your prompt.

## Quick start

1. Get the code and install it:

   ```sh
   git clone https://github.com/Luigigreco/claude-code-model-advisor.git
   cd claude-code-model-advisor
   python3 install.py
   ```

2. Merge the block it prints into `~/.claude/settings.json`, next to any hooks you already have.
3. In `~/.claude/model-router/config.json`, change `"phase": "observe"` to `"phase": "trial"`. About half of your sessions will now see advice.
4. Work as usual, then [compare the two groups](#reports).

Requirements and options are in [Get the code](#get-the-code) and [Install](#install).

`model-router` is the project's earlier name. The install folder and the Python package still use it.

## Why this one

Many routers publish their own benchmark. This one lets you test the advice on your own work.

- **Advice against no advice.** In the `trial` phase, whole sessions are assigned at random. The control group sees nothing.
- **Quality first.** You score the answers without the group label, then compare.
- **Small enough to read.** The hook is about 600 lines of Python, with no dependencies and no network calls.

It is not the most capable router, and it has not been shown to save money. If you want automatic switching, choose [another project](#similar-projects).

## How it works

```
prompt -> classify -> compare with the current model -> pick the group -> log -> advise, or stay silent
```

Classification uses keywords and word counts, with no LLM call.

| Class      | Typical trigger                                                                     | Suggestion                               | When it speaks                         |
| ---------- | ----------------------------------------------------------------------------------- | ---------------------------------------- | -------------------------------------- |
| `routine`  | starts with rename, format, list, translate…, up to 30 words                        | subagent on Haiku, low effort            | the session model is higher or unknown |
| `standard` | anything not matched by the other rules                                             | subagent on Sonnet, medium effort        | the session model is higher            |
| `hard`     | contains debug, refactor, architecture…, or more than 60 words                      | subagent on Opus, high effort            | the session model is lower             |
| `frontier` | contains strategy, trade-offs, design from scratch…                                 | consider `/model` for the frontier model | not already on it                      |
| `context`  | starts with ok, yes, that, do it…, up to 15 words; most prompts of 8 words or fewer | none                                     | never                                  |

`hard` prompts of 8 words or fewer also stay silent: a subagent would lack the context.

Keywords are crude. After that `context` opening check, a `frontier` word wins wherever it appears, so "rename the strategy class" counts as `frontier`.

The exact models live in `router-map.json`, with a source link or a stated assumption for each choice.
The map still names Sonnet 5.5 and Opus 5.5, the models used in the author's trial. For newer versions, see [Change the models](#change-the-models).
The word-count thresholds are assumptions too. Calibrate them on your own logs.

**Language:** the classifier understands English and Italian. Advice and installer output are in English. These are still in Italian: messages and `--help` of the report tools, messages of `purity.py`, most code comments, the notes in `router-map.json`, and two fixed words in the report data, `giudicato` and `[MODELLO]`.

## The experiment

| Phase               | Who sees advice                            |
| ------------------- | ------------------------------------------ |
| `observe` (default) | nobody, it only logs                       |
| `trial`             | a random share of sessions, 50% by default |
| `active`            | every session                              |

- The group comes from a hash of the session id and a seed created at install time. A session keeps its group while seed and fraction stay the same.
- Eligibility is computed the same way in both groups, so you compare like with like.
- The report draws a sample with neutral ids and model names masked. The group is stored in a separate section of the same file: give a judge only the `--out-sample` file, which leaves it out.
- The judge is not fully blind: an answer may mention a subagent and give the group away.
- `reconcile.py` checks the transcripts to see whether a delegation followed the advice, and with which model. It does not check the effort.

The report compares **judge scores** between the groups. It does not compare tokens or cost: you would have to compute those from the transcripts.

No judge is included. You bring your own, human or model: see [Reports](#reports).

## Get the code

Requires Python 3.11 or later, on macOS or Linux. The author has used it in real sessions on macOS only; on Linux only the automated tests have run.

```sh
git clone https://github.com/Luigigreco/claude-code-model-advisor.git
cd claude-code-model-advisor
```

## Install

```sh
python3 install.py
```

The code goes to `~/.claude/model-router`. To use another folder, set `MODEL_ROUTER_HOME` to an absolute path.

The installer does not edit `settings.json`. It prints a `UserPromptSubmit` block: merge it by hand into `~/.claude/settings.json`, next to any hooks you already have.

Nothing is suggested until you change the phase. In `~/.claude/model-router/config.json`, change `"phase": "observe"` to `"phase": "trial"`.
Leave `seed` as the installer wrote it: a new seed reshuffles the groups.

Reinstalling updates the code and leaves your config and exclusions untouched.
If the folder holds the code but not the `.model-router-install` marker, the installer stops unless you pass `--force`.

### Turn it off

- For one environment: set `MODEL_ROUTER_DISABLE=1`. Nothing is logged either.
- For a project, a prompt prefix or an entrypoint: see below.

### Exclude a project

Edit `~/.claude/model-router/exclusions.local.json`:

```json
{
  "schema_version": 1,
  "cwd_contains": ["/clients/acme/"],
  "prompt_prefixes": ["/deploy"],
  "entrypoints": []
}
```

- `cwd_contains`: any part of the folder path. It is case-sensitive, and `~` is not expanded.
- `prompt_prefixes`: the first words of the prompt, in any case. A space or the end of the prompt must follow, so `/deploy` does not match `/deploy:prod`.
- `entrypoints`: exact match with the `CLAUDE_CODE_ENTRYPOINT` environment variable.

A misspelled key is ignored with no warning. If the file is not valid, the router stays silent everywhere and logs `silent_no_exclusions`.
To check a rule, send a prompt that it should match. The last log line must show `"action": "silent_excluded"`.

### Change the models

Copy `model_router/router-map.json` to `~/.claude/model-router/router-map.json` and edit the copy.
Do not edit the file inside `model_router/`: reinstalling and uninstalling both replace or delete that folder.
If you change `model`, change `alias` too: the router uses both to recognize a model.

To override single fields, put a `router-map.local.json` next to your copy. `schema_version` is required:

```json
{ "schema_version": 1, "classes": { "routine": { "effort": "medium" } } }
```

An invalid map silences the router. The only sign is `error_decide` in the `action` field of the log. It appears only in the `trial` or `active` phase, on prompts where the router looks up the map: a `routine` prompt always does.

## Uninstall

First remove the hook block from `settings.json`, then run:

```sh
python3 install.py --uninstall
```

This removes `hook.py`, `reconcile.py` and the whole `model_router/` folder.
Your config, exclusions, logs, and any `router-map.json` or `router-map.local.json` outside `model_router/` stay.
The reports folder, `~/model-router-reports` in the examples below, stays too: delete it by hand.
If you installed with `MODEL_ROUTER_HOME`, set it here too. For a folder without the marker, add `--force`.

## Reports

Run these from the cloned repo. If you use `MODEL_ROUTER_HOME`, replace `~/.claude/model-router` with your folder.

**1. Check which advice was followed**

```sh
python3 src/reconcile.py \
  --log ~/.claude/model-router/logs/router.jsonl \
  --transcripts ~/.claude/projects \
  --out ~/.claude/model-router/logs/reconciled.jsonl \
  --summary ~/.claude/model-router/logs/reconcile-summary.json
```

**2. Draw the sample**

```sh
SEED=$(python3 -c 'import json, os; print(json.load(open(os.path.expanduser("~/.claude/model-router/config.json")))["seed"])')
PYTHONPATH=src python3 -m model_router.report \
  --transcripts ~/.claude/projects \
  --log ~/.claude/model-router/logs/router.jsonl \
  --out ~/model-router-reports \
  --trial-seed "$SEED" \
  --sample-size 100000 \
  --out-sample ~/model-router-reports/sample.json
```

`--sample-size 100000` takes every eligible prompt. The default is a random 40, which changes as your log grows and would reject answers you have already judged.

**3. Judge, then compare**

Give the judge only `sample.json`. It holds your prompts and Claude's answers: an external model used as judge receives them.
Write the scores to `~/model-router-reports/judgments.json`:

```json
{
  "judge_models": ["name-of-your-judge"],
  "batches": [[{ "id": "id-from-the-sample", "verdict": "giudicato", "score": 4 }]]
}
```

- `verdict` must be exactly `giudicato`, Italian for "judged". Entries with any other word are kept but not counted, with no warning.
- The code sets no scale. The author used 1 to 4, with 4 the best. Scores of 1 and 2 are also counted as `low`.

Run the command of step 2 again with `--judgments ~/model-router-reports/judgments.json`. The comparison is in `arm_results`, in the `weekly-*.json` file.

Claude Code deletes old transcripts (`cleanupPeriodDays` setting). Finish judging before they expire: an answer whose transcript is gone is no longer in the sample.

**These files contain your prompts and Claude's answers in clear text.** Only model names are masked.
A secret typed into a prompt stays readable. Files are created with 0600 permissions. Do not commit them.

## Share your results

One person's trial is too small to settle the question. If you run one, open an [issue](https://github.com/Luigigreco/claude-code-model-advisor/issues) with:

- the number of scored answers in each group, and the mean scores from `arm_results`
- who judged, human or model, and on what scale
- anything you changed in the map

"No difference" is a useful result too. Paste only the numbers, never the report files: they contain your prompts.

## What the hook logs

One JSON line per prompt, in `~/.claude/model-router/logs/router.jsonl`. The prompt text is never written, only its SHA-256.

| Field               | Meaning                                                    |
| ------------------- | ---------------------------------------------------------- |
| `ts`                | UTC timestamp                                              |
| `session_id`        | session id, up to 128 characters                           |
| `prompt_sha`        | SHA-256 of the prompt                                      |
| `phase`             | current phase                                              |
| `class`             | class given to the prompt                                  |
| `arm`               | `treated`, `control` or `none`                             |
| `advised`           | true if advice was shown                                   |
| `eligible`          | true if there was a delegation to suggest, in either group |
| `action`            | what the router did, or why it stayed silent               |
| `model`, `effort`   | what was suggested, empty if nothing                       |
| `context_dependent` | true if the prompt depends on earlier context              |
| `rule`              | classifier rule that decided                               |
| `words`             | word count                                                 |
| `seed`              | trial seed, up to 64 characters                            |
| `error`             | error type, only when something failed                     |

## Similar projects

Compared from their READMEs on 27 and 28 December 2026. Except for parts of AutoMode, the code was not reviewed, so corrections are welcome.

| Project                                                                          | Choose it if you want                                                                           |
| -------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| [claude-code-router](https://github.com/musistudio/claude-code-router)           | a local gateway that routes across many providers and agents                                    |
| [weave-os/router](https://github.com/weave-os/router)                            | a hosted or self-hosted proxy that picks a model for each API request                           |
| [claude-model-router-hook](https://github.com/tzachbon/claude-model-router-hook) | subagents routed when they spawn, and optional autoswitch for new sessions                      |
| [auto-model-router](https://github.com/IuriiTurok/auto-model-router)             | a plugin that delegates automatically, runs independent parts in parallel and estimates savings |
| [model-matchmaker](https://github.com/coyvalyss1/model-matchmaker)               | Cursor support, with prompts blocked there when the model does not fit                          |
| [AutoMode](https://github.com/mralexivy/AutoMode)                                | automatic routing that tunes itself, with its own control group comparing routing rules         |
| **this project**                                                                 | a randomized comparison of advice against no advice, on your own sessions                       |

Most of them do more routing than this one. This project's focus is measurement.
Two of them were studied as design references, with no code copied: see `NOTICE`.

## Known limitations

**Evidence**

- Savings are not measured, and the effect on answer quality is unknown: see [Key facts](#key-facts).

**Platform and hook**

- macOS and Linux only, no Windows.
- Grok Build also loads Claude Code hooks by default, but its guide says it discards the advice of this kind of hook. Its sessions could then be logged as if advice had been shown. If you use both, turn off Claude hooks there: `[compat.claude] hooks = false` in `~/.grok/config.toml`.
- `MODEL_ROUTER_HOME` must be an absolute path: the hook does not expand `~` or relative paths.
- Without a `router-map.json` in the router folder, both the map and `router-map.local.json` are read from `model_router/`, which reinstalling replaces.
- The hook reads standard input without a size limit, and the printed block sets no timeout.
- The pip package does not include `reconcile`, which the report needs. Use `install.py`.

**Privacy**

- Prompts from excluded projects still leave a log line, with session id, hash and word count.
- The SHA-256 of a short or predictable prompt can be guessed by trial.
- An exclusion applies from when you add it. Prompts already logged stay in the report.
- Exclusion works per prompt. The answer to an allowed prompt may quote or continue excluded work from the same session, and end up in the report.
- `.gitignore` does not cover config, exclusions, local map, logs or reports. Do not commit them.

**Reports**

- If the same prompt repeats in a session and one copy has no log line, the report may pair the wrong answer.
- Transcript analysis gets very slow with many reminder blocks that are opened and never closed.
- The report (`weekly-*.json` and `--out-sample`) follows symlinks when writing: it replaces the content of the target file and sets its permissions to 0600.
- `--out` and `--summary` of `reconcile.py` do the same.

**Installer and CI**

- `--uninstall` also accepts a symlink or a folder as the `.model-router-install` marker, and deletes a folder of that name with its content. Installing with such a folder fails instead.
- CI uses actions pinned to a tag, and tools without a pinned version.
- The CI history scan does not read commit authors or messages.
- The secret scan finds an `sk-` key at the start of a word, after a written newline and after `%3D`. It misses other encodings such as `%20`, `%22` or `\u003d`, and keys right after a terminal color code.

## Frequently asked questions

### How to choose Haiku vs Sonnet vs Opus in Claude Code

claude-code-model-advisor suggests Haiku with low effort for short routine tasks such as renaming, formatting or listing, Sonnet with medium effort for standard tasks, and Opus with high effort for tasks such as debugging, refactoring or architecture. For Haiku, Sonnet and Opus, it suggests delegating to a subagent. These mappings are approximations based on keywords and word counts, and you can change them in `router-map.json`.

### Can a Claude Code hook switch the model?

The claude-code-model-advisor hook cannot switch the model of a running session. It sends advice to Claude as extra context next to the prompt. For prompts about strategy or trade-offs, it can suggest considering Claude Code's `/model` command. If you want automatic switching, see [Similar projects](#similar-projects).

### Does claude-code-model-advisor need an API key or a proxy?

No. The claude-code-model-advisor hook runs locally, with no proxy, no API key, no network calls and no runtime dependencies. It classifies prompts without calling a language model. If you give the report sample to an external model as a judge, that model receives the prompts and answers in the sample.

### Why does claude-code-model-advisor show no advice after installation?

The default phase is `observe`, which logs activity and shows no advice. To start the experiment, change `"phase": "observe"` to `"phase": "trial"` in `~/.claude/model-router/config.json`, and check that you added the hook block printed by the installer to `~/.claude/settings.json`. In the `trial` phase, the control group still receives no advice. The hook also stays silent on short, context-dependent prompts.

### Does model advice improve answers or reduce costs in Claude Code?

This has not been shown. In the author's trial of claude-code-model-advisor, up to 28 December 2026, 62 prompts were eligible and 29 had advice shown. 40 answers were scorable, 19 with advice and 21 without. Two passes by an AI judge scored them on a scale from 1 to 4: one put the advice group behind by 0.04 points, the other put it ahead by 0.16. Savings have not been measured, and the effect on answer quality is unknown.

### Does claude-code-model-advisor store my prompts?

The claude-code-model-advisor hook log never stores the prompt text. It stores a SHA-256 hash of each prompt and metadata. The hash of a short or predictable prompt can be guessed by trial. The report files do contain prompts and Claude's answers in clear text; they are created with owner-only permissions (0600), and you should not commit them.

### Does claude-code-model-advisor work on Windows, macOS or Linux?

claude-code-model-advisor runs on macOS and Linux with Python 3.11 or later, and does not support Windows. Use in real sessions has been tested on macOS; on Linux, the automated tests have run.

### How do I turn off or uninstall claude-code-model-advisor?

Set `MODEL_ROUTER_DISABLE=1` to turn off claude-code-model-advisor for one environment; nothing is logged while it is disabled. To uninstall, remove the hook block from `~/.claude/settings.json`, then run `python3 install.py --uninstall`. Your configuration, exclusions, logs and reports remain, and you can delete them by hand.

## Development

```sh
python3 -m pip install -e ".[dev]"
pytest
ruff format --check .
python3 -I purity.py .
```

`purity.py` scans the tree for personal paths and tokens, using the generic rules in `.purity-terms`.
Keep project-specific terms in a file outside the repo and pass it with `--extra FILE` or `PURITY_EXTRA`: one plain term per line, no regular expressions.

## How to cite

To cite claude-code-model-advisor, use the "Cite this repository" link in the About section of the repository, or see [CITATION.cff](CITATION.cff).

## License

MIT. See `LICENSE` and `NOTICE`.

# MARCO core

MARCO is a desktop agent for your Mac. You type what you want in plain words, MARCO writes a short plan of steps, and then it carries the plan out: opening apps, managing files, drafting Gmail, writing code and opening it in VS Code. Anything that changes or deletes something, or reaches another person, waits for your OK first.

This is version 0.1. It runs in the Terminal and uses only Python's standard library, so there is nothing to pip install.

## Setup on your MacBook

You need Python 3.9 or newer. macOS asks to install the command line tools the first time you type `python3` in Terminal; say yes and that gives you one.

1. Install Ollama from ollama.com (download the Mac app and drag it to Applications), or run `brew install ollama` if you use Homebrew. Open it once so it runs in the menu bar.
2. Download the model MARCO uses. It's about 2GB and fits in 8GB of RAM:

   ```
   ollama pull qwen2.5:3b
   ```

3. Put this `marco` folder somewhere, for example `~/Projects/marco`, then:

   ```
   cd ~/Projects/marco
   python3 -m marco doctor
   ```

   `doctor` should say `ollama  ready` and `Using: ollama`.

4. Start MARCO:

   ```
   python3 -m marco
   ```

Optional: copy `.env.example` to `.env` and add a free Groq key. MARCO then uses Groq whenever Ollama isn't running. To send mail directly (instead of opening a draft), add a Gmail app password there too.

If you want to type `marco` from any folder, add this line to `~/.zshrc` (change the path if you put the folder elsewhere) and open a new Terminal window:

```
alias marco="PYTHONPATH=~/Projects/marco python3 -m marco"
```

## Using it

```
marco> open Spotify
marco> list files in ~/Downloads
marco> write a python script that renames my screenshots by date
marco> email ravi@example.com about the demo on Friday
marco> move ~/Desktop/report.pdf to ~/Documents, then quit Preview
```

Other commands inside MARCO: `tools` shows every tool and its risk level, `log` shows recent activity, `doctor` checks the setup, `quit` leaves.

From the shell you can also do one thing and exit (`python3 -m marco "open Notes"`), see a plan without running it (`--plan-only`), or run only the safe steps (`--dry-run`).

The first time MARCO quits an app or deletes a file, macOS will ask whether Terminal may control that app or Finder. That's macOS checking with you; allow it if you want MARCO to do those things.

## How approval works

Every tool has a risk level written into `marco/tools.py`. The model can suggest tools, but the level always comes from that table, so a model mistake can't make a delete look harmless.

| Level | What happens | Tools |
|---|---|---|
| safe | runs straight away | list, read and open files, open apps, Gmail draft, write code, open in VS Code, web search |
| confirm | asks y/N | write or move files, quit apps, run a Shortcut |
| external | asks y/N and warns it leaves your Mac | send Gmail |
| destructive | you have to type `yes` | delete (goes to the Trash), run code |

If you say no to a step, MARCO stops the rest of that plan, since later steps usually depend on it. Overwritten files are copied to `~/.marco/backups` first. MARCO won't touch anything outside your home folder or inside `.ssh` and similar folders. Everything it plans, every yes or no, and every result goes into `~/.marco/audit.jsonl`.

## How the pieces fit

```
marco/
  cli.py       the Terminal chat and the approval prompts
  planner.py   request -> plan; checks every step against the tool table
  llm.py       Ollama, Groq and OpenRouter, tried in that order
  tools.py     the tools and their risk levels
  executor.py  runs a plan, asks for approval, stops on a no or an error
  audit.py     the activity log
  config.py    settings from .env
tests/         python3 -m unittest discover tests
```

When no model is reachable, the planner falls back to simple keyword rules. They handle the common requests above and ask you to rephrase anything else, so MARCO still works offline, just less cleverly.

To add a tool, write a function in `tools.py` that takes `ctx` plus its arguments and returns a string, then register it with `_add(Tool(...))` and pick its risk level. The model sees the new tool automatically.

## Known limits in 0.1

- Plans are made once up front. MARCO doesn't yet look at a step's result and re-plan.
- Gmail sending uses an app password over SMTP. Reading your inbox needs Google sign-in (OAuth), which isn't built yet.
- App control is open, quit and Shortcuts. Clicking around inside apps needs macOS Accessibility permissions and is the next big piece.
- A 3B model on 8GB RAM gets simple plans right but can fumble long multi-step requests. Groq's 70B model does much better if you add a key.

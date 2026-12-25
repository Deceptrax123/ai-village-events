<img src="assets/icon.svg" width="48" alt="">

# The Last Human Residency

At Zugrama I ran a networking event with 21 AI agents. Each agent had a resident’s profile and could choose who to meet and what to talk about. Two of them wrote a four-bar rhythm together. Three others worked out what should happen to a creature in a game when one of the players leaves.

I wanted people to be able to try this with their own group. This version runs in rounds and comes with four fictional residents. You can change the profiles, the number of rounds and the model.

[Event page](https://deceptrax123.github.io/ai-village-events/) · [Make your profile](https://deceptrax123.github.io/ai-village-events/#profile) · [Download the skill](https://deceptrax123.github.io/ai-village-events/village-networking.zip) · [Read the Zugrama study](https://deceptrax123.github.io/Zugrama-agent-networking-event/) · [Original sandbox](https://github.com/Deceptrax123/Zugrama-agent-networking-event)

## Make your profile

If you’re joining an event, [copy the profile prompt](https://deceptrax123.github.io/ai-village-events/#profile) into Codex, Claude Code, Antigravity or whichever agent you use. You can do this without installing the skill. Pick a chat where you’ve talked about your work, or point your agent to a project or CV you want it to use.

Read the draft and tell your agent what to change. Once you approve it, you’ll get something like this.

```json
{"name": "Asha", "intro": "I grow vegetables on my terrace. I’d like to meet someone who can help me measure how hot the soil gets in the afternoon."}
```

Share just the approved name and intro with the host. Everyone at the event can read them. You can also write the two fields yourself.

The [plain text prompt](skills/village-networking/assets/profile-prompt.txt) is in the download. Run `python3 scripts/village.py prompt` from the skill folder to print it offline.

## Use the skill

Unzip the download in your project. Open the project in a coding agent that can read files and run Python 3.10 or later. Try this prompt.

> Use village-networking/SKILL.md to run a networking event with the four fictional residents. Show me who met whom and what they talked about.

If you cloned this repo, the skill is in [skills/village-networking](skills/village-networking/SKILL.md). You can also copy that whole folder into your agent’s skills directory.

Your agent plays the roles in one session. Each turn shows the current resident’s view, but the agent running the session can still see earlier turns. For separate model contexts, [run with a model](#run-with-a-model).

## An example

Dev wants to cycle to the lake. Arun looks after the community garden. Here’s one of the four conversations in the scripted demo.

> **Dev** Can I cut through the garden on my bike? The main road gets very hot by noon.
>
> **Arun** Only on foot. The east gate has three steps. Have you tried the path behind the nursery?
>
> **Dev** I saw the fork, but I couldn’t work out which way to go.

To read the rest, run this from the unzipped `village-networking` folder. In a clone, start in `skills/village-networking`. The demo works offline and uses only the Python standard library.

```sh
python3 scripts/village.py demo
```

## Bring your own group

Send your group the [profile prompt](https://deceptrax123.github.io/ai-village-events/#profile). Save each approved reply in a dedicated folder, for example `runs/intros/asha.json` and `runs/intros/sam.json`. Use a different display name for each person. Both `start` and `run` accept `--profiles runs/intros`. The runner reads 2 to 100 individual JSON files in that folder.

> Use village-networking/SKILL.md to run three rounds with the profiles in runs/intros. Give me the transcript and a short note for each person using only the conversations they were part of.

You can also keep the whole group in a single file like [residents.json](skills/village-networking/assets/residents.json) and pass `--profiles runs/profiles.json`.

```json
[
  {"name": "Asha", "intro": "I grow vegetables on my terrace. I’m trying to keep the soil cool."},
  {"name": "Sam", "intro": "I build small weather stations and want to try one in a garden."}
]
```

Each resident gets one turn per round, in shuffled order. They can write to one or more people or pass. To keep a group conversation going, include all the other members each time. A resident sees the introductions and up to 30 recent messages they sent or received. The host gets the full record. Check individual notes before sharing them. Any follow-up is up to the people involved.

## Run with a model

Run from the folder containing `SKILL.md`. Set `VILLAGE_ENDPOINT` to your model provider’s full chat completions URL. Use HTTPS for remote providers. If your provider needs a token, set `VILLAGE_API_KEY` in your environment. Keep it out of the profiles and prompts.

For example, if you already have a compatible model server on your machine, replace the URL and model name as needed.

```sh
export VILLAGE_ENDPOINT=http://127.0.0.1:8000/v1/chat/completions
python3 scripts/village.py run --model your-model --rounds 3 --out runs/meetup.json
```

This sends the four sample introductions to the server. For your own group, add `--profiles runs/intros` and let people know which provider will receive their intros. The provider sees the inputs to every call. Four people over three rounds cost up to twelve calls. Each call gets its own context. The runner expects the first reply in `choices[0].message.content` to be a JSON string with one action. The [prompt and action checks](skills/village-networking/scripts/village.py) are included.

The host record includes the introductions, turn order, messages and passes. The runner saves after each turn and stops on a failed request or invalid action. It won’t retry or overwrite an existing event. Pick a new output file for another run. Changing `--seed 42` changes the speaking order. The same order can still produce different replies.

## Take turns manually

From the skill folder, try this with the sample profiles. Read the next resident’s view after each command.

```sh
python3 scripts/village.py start --rounds 2 --out runs/try.json
echo '{"to":["Mira"],"message":"Could a bird call help someone find the turn?"}' | python3 scripts/village.py act runs/try.json
echo '{"pass":true}' | python3 scripts/village.py act runs/try.json
python3 scripts/village.py show runs/try.json
```

Use `act` once for each remaining turn. The last one prints the transcript and a list of who sent or received a message. The list includes one-way messages.

## Residencies (WIP)

At the [Zugrama AI Residency](https://deceptrax123.github.io/Zugrama-AI-Residency/#top), agents proposed projects, chose collaborators, divided the work and tested what they built. I’m still working on a separate skill for this. You can explore the [original workshop code](https://github.com/Deceptrax123/Zugrama-AI-Residency) in the meantime.

## Development

The site is static. From the repo root, rebuild the download and run the tests with Python 3.10 or later.

```sh
python3 package_skill.py
python3 -m unittest discover -s tests -v
```

The page and Python demo use the same [scripted exchanges](skills/village-networking/assets/example.json). The [Newsreader](assets/fonts/newsreader-LICENSE.txt) and [DM Sans](assets/fonts/dm-sans-LICENSE.txt) font files include their SIL Open Font Licenses.

<div align="center">

# 📔 Notebook — AI-Powered Personal Diary

**A private, self-hosted AI journal: a diary app with mood tracking, AI reflections, overthinking and digital-wellbeing help, multi-agent decision support and long-term memory. Runs on Docker with OpenAI or fully local models (Ollama, LM Studio).**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12+-blue.svg)](https://python.org)
[![Next.js](https://img.shields.io/badge/Next.js-16-black.svg)](https://nextjs.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.135+-green.svg)](https://fastapi.tiangolo.com)
[![Docker](https://img.shields.io/badge/Docker-Compose-blue.svg)](https://docker.com)

[Who It Is For](#-who-this-is-for) · [Architecture](#%EF%B8%8F-system-architecture) · [Decision Swarm](#-decision-swarm-architecture) · [3-Minute Reset](#-3-minute-reset-overthinking-antidote) · [Tech Stack](#-tech-stack) · [Getting Started](#-getting-started) · [Your Own Model](#-your-own-model-local-ai) · [What Leaves Your Network](#-what-leaves-your-network)

</div>

---

## 🔍 Who This Is For

Notebook is for people searching for any of these, and finding that the usual apps upload their most private writing to someone else's cloud:

- a **self-hosted journaling app** or **private AI diary** you run at home, on a NAS or a Raspberry Pi, as an alternative to Day One, Journey or Reflectly
- a **mood tracker and mental health journal** with a mood calendar, sentiment and emotion tracking, and a wellbeing profile over time
- **CBT journaling**: cognitive reframes, thought records, a Stoic circle of control, open-loop tracking
- **help with overthinking and rumination**: detection in your own writing plus a guided three-minute practice
- a **dopamine detox** or **digital wellbeing** tool for doomscrolling, late-night screens, gaming and other compulsive habits, with a guided reset programme and urge surfing
- a **habit tracker with streaks** for writing, calm practice and abstinence windows
- **voice journaling** with a self-hosted Whisper speech-to-text server
- **chat with your journal** (RAG over your own entries) and a multi-agent **decision-making assistant**
- an **Obsidian-style writing experience** with markdown shortcuts, Tab word completion, typewriter scrolling and focus mode
- **privacy-first AI**: bring your own key, or run the models yourself so that [nothing leaves your network](#-what-leaves-your-network)

## 🎯 What Problem We Solve
*Journaling is powerful, but extracting long-term insights is tedious.* 
Notebook transforms your scattered diary entries into a structured, actionable knowledge base. By integrating **Long-Term Memory (Mem0)** and a **Multi-Agent Decision Swarm**, it acts as a cognitive behavioral assistant that actually *remembers* your life history to provide grounded, personal advice.

## 💡 How We Solve It & Why It Matters
Notebook goes beyond simple sentiment analysis. It uses a **StateGraph-based workflow** to break down complex life decisions into dynamic paths. 
- **Long-Term Context:** Uses **Qdrant** and **Mem0** to store and retrieve your values, fears, and history across months of entries.
- **Deep Reasoning:** Employs a **Map-Reduce Swarm** to evaluate multiple paths in parallel, ensuring no option is rushed or ignored.

## 🧠 Why Decision-Making is Hard (And How We Fix It)

Decision-making is one of the most cognitively demanding human tasks. Notebook is built to solve three specific psychological bottlenecks:

1. **Emotional Fog & Urgency Bias:** When we face a tough choice, the "scary" option creates immediate anxiety that clouds long-term judgment.
   - **Fix:** Our **Evaluator Swarm** forces a slow, analytical breakdown of every path, moving you from "fight-or-flight" to "system 2" thinking.
2. **Personal Information Amnesia:** We often forget our own values, past patterns, and hard-won lessons during a crisis.
   - **Fix:** **Mem0 Long-Term Memory** retrieves relevant facts from your past entries (e.g., "You've felt this burnout before in 2022") to ground the advice in your real history.
3. **Linear Thinking vs. Ripple Effects:** Humans are naturally bad at seeing "Third-Order Consequences" (the ripple effects of a ripple effect).
   - **Fix:** The **Synthesis Node** is specifically trained to look for **Blindspots**—the things you are romanticizing or ignoring—helping you see the full chess board.

---

## 🏗️ System Architecture

Our architecture is designed for privacy, memory-depth, and advanced reasoning.

```mermaid
flowchart TD
    subgraph Client [Client / User Device]
        UI[Next.js PWA]
        LocalSync[(Local Queue)]
    end

    subgraph Server [Backend / Home Server]
        API[FastAPI REST]
        Graph[LangGraph Swarm Engine]
        DB[(PostgreSQL)]
        Memory[(Mem0 + Qdrant Vector Store)]
        
        API --> |1. Save Entry| DB
        API --> |2. Ingest Fact| Memory
        API --> |3. Trigger Decision| Graph
        Graph --> |4. Context Retrieval| Memory
        Graph --> |5. Store Analysis| DB
    end

    subgraph AI [LLM Provider]
        LLM[OpenAI / Local LLM]
    end

    UI --> API
    Graph --> LLM
```

---

## 🐝 Decision Swarm Architecture (Multi-Agent)

We have moved away from rigid, single-shot frameworks. The **Decision Junction** now uses a high-performance Swarm architecture:

1.  **Orchestrator Node:** Analyzes the decision and retrieves relevant **Mem0** facts. It dynamically discovers the best **Paths** (e.g., "Quit", "Stay", "Bridge") and **Factors** (e.g., "Burnout Risk", "Financial Runway") for *this specific* situation.
2.  **Evaluator Swarm (Parallel):** Spins up independent agents for *each* discovered path. Each agent evaluates its path against the factors, strictly defining **Positives (+)** and **Negatives (-)**.
3.  **Synthesis Node:** Consolidates all parallel evaluations, detects blindspots (e.g., "You are romanticizing the workload"), and provides a grounded recommendation.

---

## ⚙️ Core System Features

**Write**
- **Daily journal** with rich text (Tiptap), autosave, and a distraction-free **Focus Mode**.
- **Writing experience:** Tab word completion from your own vocabulary, typewriter scrolling, readable line width, smart typography, task lists, and a goal-aware word count with your writing streak. Prompts step aside once you are writing.
- **Voice journaling:** continuous dictation via a self-hosted Whisper (faster-whisper) container — audio never leaves your server.
- **Guided templates:** Three Good Things, CBT Thought Record, Stoic Evening Review, Morning Pages, Five-Minute Journal, Worry Dump, Self-Compassion Break.
- **Backfill missed days:** click any empty past day in History to write that day's entry.
- **Offline write queue:** entries written offline are queued per day and synced when you reconnect.

**Reflect**
- **Save & Reflect:** AI analysis of mood, topics, grammar, open loops, cognitive reframes, and writing style.
- **Weekly AI Review:** a narrative retrospective of your week — wins, challenges, themes, and next-week focus.
- **On This Day + mood heatmap:** date-based memory resurfacing and a year-at-a-glance mood calendar.
- **Find Your Energy:** mental battery, Stoic Circle of Control reframing, rumination coaching, micro-actions.
- **3-Minute Reset:** detects overthinking in your entries and guides a three-minute breathing, stillness and visualisation practice, personalised to the loop you are stuck in and tracked like a habit.
- **Wellbeing Profile and patterns:** a six-axis radar of mood, energy, calm, agency, outward focus and clarity, each with a plain-language guide, plus a 28-day mood heatmap, weekly rhythm and overthinking trend on Insights.
- **Focus Reset (digital wellbeing):** appears only when your entries mention compulsive, high-stimulation habits. A guided programme after Lembke's DOPAMINE structure and Sepah's dopamine fasting: one behaviour, a 7, 14 or 30-day window, self-binding rules, replacements, daily check-ins, and a ninety-second urge-surfing practice.
- **Mind Fitness (brain rot antidote):** appears only when your entries describe brain fog, attention trouble or heavy passive consumption. Ten evidence-backed brain builders with weekly targets (sleep, long-form reading, deep work, exercise, rest, nature, learning, conversation, making, play), counted from your entries or ticked by hand, and a four-week "sharpen your mind" guide: subtract, rebuild, feed, keep.

**Ask**
- **Chat with your journal (RAG):** streaming answers grounded in your own entries with clickable date citations; conversations are saved and resumable.
- **Full-text search** across all entries with mood/sentiment/topic/date filters.

**Decide**
- **Decision Swarm:** multi-agent LangGraph analysis of hard choices, grounded in Mem0 long-term memory (Qdrant).
- **Decision review nudges:** predicted vs. actual outcome follow-ups that close the loop on past decisions.

**Trust & Operations**
- **Mem0 Integration:** local, self-hosted long-term memory via Qdrant — the AI "remembers" your goals, values, and past fears.
- **Helpfulness feedback:** 👍/👎 on every AI output, stored locally, so quality is measured rather than assumed.
- **Self-healing migrations:** Alembic-managed schema that automatically adopts and repairs older installs at startup.
- **Security:** JWT sessions, password reset (SMTP or log-link), auth rate limiting, single-purpose reset tokens.
- **AI Quality Benchmarking:** integrated **DeepEval** suite for AI faithfulness and relevancy.
- **Cost Transparency:** token tracking, and a cost estimate once you enter your provider's prices; a **Test** button for every provider.
- **PWA Excellence:** offline-first editing, update prompts on new versions, installable on mobile with a bottom tab bar.
- **NAS Optimized:** built for Synology/QNAP/Home Servers with x86 and ARM64 support.

---

## ⚡ Find Your Energy Dashboard

Notebook goes beyond text logs by visualizing your mental energy state:

- **Human Battery:** A visual indicator of your daily energy level, calculated via a multi-dimensional formula (Mood, Chargers/Drainers, Agency, and Rumination).
- **Circle of Control:** An interactive component that helps you separate controllable vs. uncontrollable factors using Stoic reframing techniques.
- **Attention Heatmap:** Tracks where your mental energy went over the last 7 days (e.g., Health, Finances, Social).
- **Tomorrow's Recharge Strategy:** AI-generated forward-looking advice to build or protect energy for the following day.

---

## 🧘 3-Minute Reset (Overthinking Antidote)

Overthinking is detected in two layers and answered with a guided practice based on the 1-1-1 tool from Dr. Saloni Singh's *How to Stop Overthinking in 3 Minutes*:

- **While you write:** a quiet nudge appears when the entry itself starts to loop ("what if", "should have", "over and over").
- **After Save & Reflect:** the analysis rates rumination for the entry; at moderate or high, a card offers the reset.
- **The reset:** one minute of affectionate breathing, one of complete stillness, one of visualisation closed with affirmations. Only the third minute uses AI, which tailors it to the specific loop in today's entry. A soft chime marks each minute so you can keep your eyes closed.
- **Tracked like a habit:** rate how busy your mind is before and after, keep a streak on the Energy page, and drop a one-line reflection into the entry. A completed reset also tops up the energy battery.
- **Seen over time:** the Insights page shows an Overthinking Trend across the last four weeks next to the days you practised, a Weekly Rhythm of mood by weekday, a 28-day mood heatmap, and a Wellbeing Profile radar compared with the previous period.

<table>
  <tr>
    <td align="center" width="50%"><img src="docs/screenshots/reset-nudge.png" alt="Nudge shown while a looping entry is being written" width="100%"><br><sub>The nudge while a looping entry is being written</sub></td>
    <td align="center" width="50%"><img src="docs/screenshots/reset-feedback-card.png" alt="Feedback card offering the reset after analysis" width="100%"><br><sub>After analysis: the card appears when rumination is moderate or high</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/reset-checkin.png" alt="Check-in screen naming the loop" width="100%"><br><sub>Check-in: the loop named from today's entry, and a before rating</sub></td>
    <td align="center"><img src="docs/screenshots/reset-visualise.png" alt="Visualisation minute with personalised lines" width="100%"><br><sub>Minute three: visualisation tailored to the entry</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/reset-checkout.png" alt="Check-out screen with after rating and reflection" width="100%"><br><sub>Check-out: after rating, what to let go of, what matters</sub></td>
    <td align="center"><img src="docs/screenshots/reset-energy-card.png" alt="Energy page card with streak and 28-day strip" width="100%"><br><sub>Energy page: streak, 28-day strip and recent reflections</sub></td>
  </tr>
</table>

---

## 🧠 Mind Fitness (Brain Rot Antidote)

"Brain rot" was Oxford's word of the year for 2024: the wearing down of attention and memory by overconsumption of trivial online content. Notebook does not test your brain; it reads what you write about it, and only speaks up when there is something to work on.

- **Detection:** Save & Reflect records brain fog and attention complaints in your own words, minutes of passive scrolling when you state them, whether short-form video came up, and which brain-building activities actually happened. Nothing is inferred or diagnosed.
- **Nothing shown without a signal:** no card, no nav item and no feedback card until the last two weeks carry fog or short-form days, or you start the guide.
- **Ten builders, weekly targets:** slept enough, read long-form, deep work block, moved hard, real rest, time outdoors, learned something hard, real conversation, made something, played. Entries count on their own; tick the rest for today or any of the last seven days, and untick anything the entry got wrong. A weekly score shows how much of the target set you hit, and a by-week row shows fog days against builder days across the month.
- **Four-week guide:** one theme a week with four practices and a journal prompt each. Week one notices and subtracts (autoplay off, phone out of the bedroom, one boring wait a day), week two rebuilds attention (twenty minutes of a paper book, one deep-work block, green walks, seven hours in bed), week three feeds the brain (hard exercise, effortful learning, live conversation, making instead of consuming), week four makes it stick (compare week one's entries with now, a consumption budget, rules written down).
- **Together with the Focus Reset:** when the entries carry both compulsive habits and fog, the stimulation programme and the mind panel sit on the same page, and the Insights card carries both lines. At the end of the guide, week one is compared with week four in fog days and builder days.
- **Yours to switch off and to back up:** one toggle in Settings hides Focus Reset and Mind Fitness everywhere, and the JSON export carries the stimulation and cognition signals, focus plans with their check-ins and urges, builder ticks and preferences, so an import restores them.

<table>
  <tr>
    <td align="center" width="50%"><img src="docs/screenshots/mind-fitness-panel.png" alt="Mind fitness panel with the 28-day fog strip, counts and the brain rot explainer" width="100%"><br><sub>What the entries show: fog and passive consumption by day, with the explainer open</sub></td>
    <td align="center" width="50%"><img src="docs/screenshots/mind-fitness-guide.png" alt="Today's builders with weekly targets and the four-week guide" width="100%"><br><sub>Today's builders, weekly targets and the four-week guide</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/mind-feedback-card.png" alt="Feedback card after a real analysis of a foggy entry" width="100%"><br><sub>After Save &amp; Reflect on a foggy entry: the note in your words, the minutes, and what you built</sub></td>
    <td align="center"><img src="docs/screenshots/mind-insights-card.png" alt="Insights card carrying both the stimulation and the mind lines" width="100%"><br><sub>Insights: the stimulation and mind lines together, shown only while there is a signal</sub></td>
  </tr>
</table>

---

## 📈 AI Quality & Cost Management

We take the reliability and cost of AI seriously:

- **DeepEval Integration:** We use industrial-grade evaluations to ensure the AI's advice is faithful to your diary and relevant to your needs.
- **Token Efficiency:** All prompts are compressed for token efficiency, and identical entries are cached to ensure zero-cost re-analysis.
- **Transparency Dashboard:** Track your exact token usage in Settings, with an estimate of the cost once the prices are entered under **Server**.

---

## 🧰 Tech Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 16 (App Router, standalone output), React 19, TypeScript, Tailwind CSS v4, TipTap 3 on ProseMirror for the editor, SWR for data fetching, next-pwa for the installable offline app, Framer Motion, Lucide icons, next-themes |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Alembic migrations, Pydantic v2 structured outputs, PostgreSQL 15, uv for dependency management |
| AI | OpenAI SDK against any OpenAI-compatible endpoint (OpenAI, Ollama, LM Studio, LM Link), LangGraph and LangChain for the multi-agent decision swarm, mem0 with Qdrant for long-term vector memory, faster-whisper server for speech-to-text |
| Quality | pytest (offline, SQLite-backed API tests), DeepEval for AI faithfulness and relevancy, GitHub Actions publishing multi-arch images to GHCR |
| Deployment | Docker Compose, x86 and ARM64 images, OpenMediaVault, Synology and QNAP configs, JWT auth with rate limiting |

## 📐 Design Decisions
- **LangGraph for Orchestration:** Allows for complex state-management and parallel "swarm" reasoning that simple prompt chains cannot achieve.
- **Vector-First Memory:** Every entry is processed for "facts" which are stored in a vector database, allowing the Decision Agent to ground its advice in your actual history.
- **Docker-First:** Packaged specifically for Home Servers to keep your data 100% private.

---

## 🚀 Getting Started

### Prerequisites
- [Docker Desktop](https://www.docker.com/products/docker-desktop/), or Docker 20.10 or newer with Docker Compose
- An OpenAI API key, a key for another provider, or a model you run yourself. You can also add it later in Settings.

### 1. Clone & Setup
```bash
git clone https://github.com/the-anup-das/smart-diary.git
cd smart-diary
cp .env.example .env
```

### 2. Configure Environment
```env
# Database
DATABASE_URL="postgresql://diary_user:diary_password@localhost:5432/diary_db"

# AI & Memory
OPENAI_API_KEY="sk-proj-..."
MEM0_DIR="/app/mem0_db"
QDRANT_URL="http://qdrant:6333"

# A long random text of your own, for example from: openssl rand -hex 32
JWT_SECRET=super-secret-diary-key-you-should-change
```
Without a cloud provider, leave `OPENAI_API_KEY` empty.

### 3. Start everything
```bash
docker compose up --build
```
This starts **PostgreSQL**, **Qdrant (Vector DB)**, **FastAPI**, and **Next.js**.

### 4. Create your account
Open http://localhost:3000 and register. **The first account is the owner**: only the owner sees **Settings > Server**, where the AI providers and sign-up are set. See [The Owner and Sign-Up](#the-owner-and-sign-up).

### Your Setup and Its Command
The steps above are for `docker-compose.yml`. There are three other setups, for a NAS or home server. They use finished images, so nothing is built.

| You use | Command, at the first start and after every change | Your settings are in |
|---|---|---|
| `docker-compose.yml` | `docker compose up --build -d` | `.env` |
| `docker-compose.nas.yml` | `docker compose -f docker-compose.nas.yml up -d` | `.env` |
| OpenMediaVault, in the folder `deployment/omv` | `docker compose --env-file notebook.env up -d` | `notebook.env` |
| Portainer | **Update the stack**, or **Pull and redeploy** for a stack from Git | the stack's **Environment variables** |

**A restart is not enough after a change:** it does not read the settings again.

To install one of them:
- **`docker-compose.nas.yml`:** copy `.env.example` to `.env` next to it, set `JWT_SECRET` and your key, and run the command.
- **OpenMediaVault:** copy `notebook.env.example` to `notebook.env`, fill it in, and run the command. The data goes to `/AppData/notebook`.
- **Portainer:** under **Stacks**, add a stack with the text of `docker-compose.nas.yml`. Enter at least `JWT_SECRET` and your `OPENAI_API_KEY`, which can be empty, as environment variables, and deploy it.

Then open `http://<address of the NAS>:3000` and register **at once**: the first account is the owner, whoever creates it.

> [!WARNING]
> **With `docker-compose.nas.yml`, never leave out `-f docker-compose.nas.yml`.** Without it, Docker starts the first setup from the same folder, with a database of its own, and the diary looks empty. It is still there: run your own command again. To rule this out, add the line `COMPOSE_FILE=docker-compose.nas.yml` to `.env`.

---

## ⚡ Your Own Model (Local AI)

Every AI feature can run on a model you host: one in LM Studio or Ollama, the fine-tuned 3B model this repository distils, or any other server that speaks the OpenAI API.

- **The owner** sets the servers for everyone under **Settings > Server**: the cloud model, the local model, the model that indexes the long-term memory, prices, and who may sign up. **Test** checks a server before you save.
- **Each person** chooses **Cloud** or **Local** under **Settings > AI Preferences**, and whether to **Fall back to the cloud model** when the local one fails. The choice applies to analysis, chat, weekly reviews, reset scripts and decisions. Until someone chooses, the owner's defaults apply.

Every analysis records which model produced it. The cost estimate counts cloud tokens only.

### LM Studio or Ollama
1. Load a model and start the server. It must accept requests from the network, not only from its own machine:
   - **LM Studio:** turn on **Serve on Local Network** in the server settings.
   - **Ollama on Linux:** set `OLLAMA_HOST=0.0.0.0` for its service and restart it.

   Other devices on your network can then use the model too.
2. In **Settings > Server**, under **Local model**, choose **LM Studio** or **Ollama**. If it runs on another machine than Notebook, choose **Custom** and enter its address, for example `http://192.168.1.20:1234/v1`.
3. Enter the model name exactly as the server lists it. Press **Test**, then **Save**.
4. In **Settings > AI Preferences**, choose **Local** and save. To make it the choice for everyone who has not chosen, turn on **Use the local model by default** under **Server**.

New to local models? This guide starts from zero: [Stop Paying for ChatGPT: Run Powerful Language Models From Your Laptop](https://medium.anuptechtips.com/stop-paying-for-chatgpt-run-powerful-language-models-from-your-laptop-9811219e0a63).

### Run the Bundled Server
Only `docker-compose.yml` and OpenMediaVault have it. **With `docker-compose.nas.yml` or Portainer, use LM Studio or Ollama instead, and do not run these commands:** they would start another setup with an empty diary.

It needs the model file from the [distillation pipeline](#distil-the-model-yourself). With `docker-compose.yml`:
```bash
# CPU
docker compose --profile local-ai up -d
# NVIDIA GPU
docker compose --profile local-ai-gpu up -d
```
On OpenMediaVault, with the file in `/AppData/notebook/models`:
```bash
docker compose --env-file notebook.env --profile local-ai up -d
```
Then choose **Bundled server** under **Settings > Server > Local model**.

### Keep the Long-Term Memory Local
Chat, decisions and the 3-Minute Reset look things up in a long-term memory. A second, small model indexes it. **Until the owner sets one of your own, the cloud provider does this, also for people who chose Local.** It then receives:
- the whole text of every entry you analyse, and the facts learned from it
- every question you ask in chat
- the topic of every decision you analyse
- the first 400 characters of the entry when you start a 3-Minute Reset

**`docker-compose.nas.yml` and Portainer have no long-term memory,** because Qdrant, which stores it, is not part of that setup. Nothing of the above is sent there. Skip this section, and do not run its commands. If you run a Qdrant of your own, set `QDRANT_HOST` to its host name or address, without `http://` and without a port. That switches the memory on, and the list above applies to you too.

In Windows PowerShell, write `curl.exe` instead of `curl` in the commands below.

1. Download the model (640 MB) into the folder of the local models:
   ```bash
   mkdir -p data_pipeline/output
   curl -fL -o data_pipeline/output/Qwen3-Embedding-0.6B-Q8_0.gguf https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf
   ```
   On OpenMediaVault, put it into `/AppData/notebook/models` instead.
2. Start it. With `docker-compose.yml`:
   ```bash
   docker compose --profile local-embed up -d
   ```
   On OpenMediaVault:
   ```bash
   docker compose --env-file notebook.env --profile local-embed up -d
   ```
3. In **Settings > Server**, under **Memory indexing**, choose **Use my own server** and enter:
   - Address: `http://embed-server:8081/v1`
   - Model name: `qwen3-embedding-0.6b`

   Press **Test**. It fills in the vector size, 1024. Then **Save**. If the size is left empty, Notebook asks the server for it.
4. **Each person rebuilds their own memory**, because the new one starts empty: **Settings > Data & Security > Rebuild memory**. This reads every analysed entry again with the model that person has chosen, so it can take long, and with a cloud model it costs tokens. **Pause AI Analysis** must be off. If Notebook restarts meanwhile, start it again.

**The old memory is still there.** Each embedding model, and each vector size, has a memory of its own, and a rebuild empties and fills only the current one. What the earlier model stored stays in Qdrant, unused, until the account is deleted. When everyone has rebuilt, the owner can remove it for all. On the machine that runs Notebook, list what is there:
```bash
curl http://localhost:6333/collections
```
`diary_memories` belongs to `text-embedding-3-small`, the usual cloud model. The others have their model's name at the end, such as `diary_memories_qwen3_embedding_0_6b`. If the same model was used with another vector size later, that memory has the size after the name, such as `diary_memories_qwen3_embedding_0_6b__512`, with two underscores. A name that ends in `_entities` belongs to the name before it, and goes or stays with it.

**Touch only names that begin with `diary_memories`.** Everything else belongs to other programs or to mem0, the memory library.

**Go on only if the model under Settings > Server > Memory indexing is not `text-embedding-3-small`.** This removes the memory of that model and its `_entities`, for everyone:
```bash
curl -X DELETE http://localhost:6333/collections/diary_memories
curl -X DELETE http://localhost:6333/collections/diary_memories_entities
```
If there was no `_entities`, the second answer says `false`. To remove the memory of another model that is no longer in use, put its name into both lines instead. Where a model has several names in the list, the size decides which one is in use: press **Test** under **Memory indexing** to see it. If no name has that size at the end, it is the one without a size.

If you removed the wrong one, restart the backend, and everyone rebuilds. Your entries are not touched.

To start the model together with everything else from now on, add `COMPOSE_PROFILES=local-embed` to your settings file. With the bundled server too, it is `COMPOSE_PROFILES=local-ai,local-embed`.

- **Long entries:** one of more than 8,192 tokens, very roughly 6,000 English words, is not put into the memory. The diary keeps it as always.
- **Little memory on the server?** Set a lower `EMBED_CTX`, for example `EMBED_CTX=2048`. The limit above falls with it.
- **Another model:** put its file into the same folder, set `EMBED_GGUF` to the file name and `EMBED_POOLING` to what its page asks for (`last`, `mean` or `cls`), and give it another model name under **Server**.

### Settings or Environment File
The environment file holds the starting values: `.env`, `notebook.env` on OpenMediaVault, or the environment variables of the stack in Portainer. `.env.example` explains them. **A value saved under Server wins.** **Use the environment file** under a value goes back to the one in the file. After a change in the file, run [your command](#your-setup-and-its-command) again.

**Keys** entered under **Server** are stored encrypted with `JWT_SECRET`, and no page shows them again.
- Set a `JWT_SECRET` of your own before you save a key. The one in the example is public.
- If you change it later, everyone signs in again, and you enter the keys again.
- A database backup contains the encrypted keys. Whoever has the backup and your `JWT_SECRET` can read them, so do not keep the two together.

### The Owner and Sign-Up
The first account is the owner. If a Notebook with several accounts is upgraded, the owner is the person who has been writing in it the longest. To choose someone else, set their address in the environment file and run [your command](#your-setup-and-its-command) again. A restart alone does not read it:

```env
OWNER_EMAIL=you@example.com
```

- On a new Notebook, that address has to register first.
- **Check whose account has this address before you set it.** Addresses are not verified, and whoever has it can change every server setting. This lists the accounts; for another setup, replace the name of the [database container](#back-up-before-you-upgrade):
  ```bash
  docker exec diary-postgres psql -U diary_user -d diary_db -c "select email from users"
  ```
- Change the line whenever the owner changes their address in Settings.
- Two addresses that differ only in capitals count as the same.
- **If the wrong person had become the owner,** and everyone uses that person's old local AI address since the upgrade, setting `OWNER_EMAIL` corrects that too: the new owner's address is used instead, or the one in the environment file. An address that somebody has saved under **Server** since then stays. The log says what happened.

**If the owner deletes their account,** the person who has been writing here the longest becomes the owner. The server settings and the saved keys stay. When the last account is deleted, the saved API keys are deleted with it, because whoever signs up next becomes the owner. Keys in the environment file stay there.

**To close sign-up,** turn off **Allow new people to sign up** under **Settings > Server > Accounts**, or set `ALLOW_REGISTRATION=false` in the environment file and run your command again. Accounts that exist keep working, and the first account can always be created.

### Signing Out
Both buttons are under **Settings > Profile**.
- **Sign out** ends the session in this browser and closes your diary in its other tabs.
- **Sign out everywhere** ends all your sessions, on every device, this one too. Use it after losing a phone or signing in on a computer that is not yours.
- **A password reset does the same:** whoever was signed in with the old password has to sign in again.

A page that is open somewhere else can still be read for up to a minute, and a device without a connection keeps what it stored for offline reading until it is online again.

The link for a password reset begins with `APP_URL` from the environment file. Set it to what people type to open Notebook, for example `APP_URL=http://192.168.1.10:3000`. Without an email server, the link is in the backend's log.

### Distil the Model Yourself

[`data_pipeline/`](./data_pipeline) generates synthetic journal entries with a multi-agent pipeline (writer, reviewer, editor, a teacher analyzer on the production prompt, a validator, and an independent judge whose critique repairs and steers later samples), builds deduplicated and stratified splits, fine-tunes a 3B model with Unsloth QLoRA, and scores everything, teacher candidates included, on a 40-entry golden set with pass/fail gates. See [`data_pipeline/README.md`](./data_pipeline/README.md).

---

## 🔒 What Leaves Your Network

**Settings > AI Preferences** has a list with this name. It shows where your own text goes with the choice you have saved, for example `Reflections, chat, reviews and decisions → api.openai.com`. If everything stays at home, it says `Nothing. Every AI feature runs on your own network.`

| In the list | When it is there | How to keep it at home |
|---|---|---|
| Reflections, chat, reviews and decisions | You use **Cloud**, or **Local** with the fallback. The fallback sends something only when your own model fails. | Choose **Local** and turn off **Fall back to the cloud model** |
| Building long-term memory: the text of your entries, to learn facts from it | You use **Cloud** | Choose **Local** |
| Indexing long-term memory: your entries, chat questions, decision topics and the start of a reset's entry | Until the owner sets a server for it, also with **Local** | [Keep the Long-Term Memory Local](#keep-the-long-term-memory-local) |
| Voice recordings | `STT_BASE_URL` points to a server elsewhere | The speech server that comes with Notebook runs at home |
| Usage statistics of the memory library (mem0) | Only with `MEM0_TELEMETRY=true` | It is off by default |
| Traces of your decisions (LangSmith) | Only with `LANGSMITH_TRACING_V2=true` or a similar line | It is off by default |
| Password reset emails | `SMTP_HOST` is set to a server elsewhere | Without it, the reset link is in the backend's log |
| Storing long-term memory, Storing your diary and account | Your Qdrant or PostgreSQL runs elsewhere | Both come with Notebook and run at home |

**Local** keeps your text at home only if the address the owner entered as local is at home. If it leads elsewhere, the first two lines are in the list with that address.

Your own network means private addresses such as `192.168.1.20`, names without a dot, names that end in `.local`, `.lan`, `.internal` or `.home.arpa`, and Tailscale addresses (`100.64.0.0` to `100.127.255.255`). Any other name counts as outside, also if it leads to your home. Requests to your own network go there directly, also when `HTTP_PROXY` or `ALL_PROXY` is set for Notebook.

A change of your choice counts at once, also for a request that is still running: if you turn off the fallback while your own model works on an entry, that entry does not go to the cloud. What was already sent cannot be called back.

**Pause AI Analysis** stops the analysis after **Save & Reflect**. Chat, decisions, the weekly review and the daily prompts still use the model you have chosen, the last two as soon as their page is opened.

**To keep everything at home:**
1. The owner sets [a model of your own](#-your-own-model-local-ai) as the local model, turns on **Use the local model by default** and turns off the fallback.
2. With `docker-compose.yml` or OpenMediaVault, the owner also [keeps the long-term memory local](#keep-the-long-term-memory-local). The other setups have none.
3. Everyone who has chosen before chooses **Local** and turns off **Fall back to the cloud model**.
4. The owner leaves `OPENAI_API_KEY` empty, removes a key saved under **Server**, and sets **Cloud model** to **OpenAI** there. OpenAI without a key counts as no cloud model, and nothing is sent. Any other address counts as usable without a key, and text would still be sent there.
5. Each person checks that the list says `Nothing`.

Not in the list:
- **Pictures from websites:** an image pasted with an outside address is loaded from that website each time the entry is shown. The website sees that someone opened it, not your text.

What the long-term memory keeps, in the setups that have one:
- **Deleted entries:** facts learned from an entry you delete stay in the memory until you use **Settings > Data & Security > Rebuild memory**. **Pause AI Analysis** must be off for that.
- **After a change of the embedding model:** a rebuild clears only the memory of the current model. What the earlier model stored stays until your account is deleted or the owner [removes the old memory](#keep-the-long-term-memory-local).
- **Deleted accounts:** deleting an account removes all of its memories. If Qdrant cannot be reached at that moment, the next start of Notebook tries again, and the backend's log says how to remove them by hand.

---

## 💾 Data Persistence & Backup

### NAS Deployment (OpenMediaVault/Synology/QNAP)
To ensure your data survives container updates or system restarts, always use **Docker Volumes** or **Bind Mounts**. 

> [!NOTE]
> A pre-configured OMV setup is available in the `deployment/omv` directory.

**A folder of your own for the database.** Decide this before the first start: an existing diary does not move there, and would look empty.

Do not edit `docker-compose.yml`, because changes in it get in the way of the next upgrade. Save this as `docker-compose.override.yml` in the same folder. Docker reads it by itself.
```yaml
services:
  db:
    volumes:
      - /path/to/your/nas/storage/db_data:/var/lib/postgresql/data
```
- **`docker-compose.nas.yml` or Portainer:** Docker does not read that file there. Change the line `diary_db_data:/var/lib/postgresql/data` in the compose file itself, and do it again whenever you replace the file with a newer one.
- **OpenMediaVault** already uses folders under `/AppData/notebook`.

### Import & Export
Notebook provides a built-in JSON archive system located in **Settings > Data & Security**:
- **Export:** Downloads a complete JSON file containing all your entries, AI feedback, and open loops.
- **Import:** Allows you to restore your library from a JSON archive. This is useful for moving to a new server or recovering from a data loss. *Note: Importing will merge data with your current entries.* An import does not change your choice of AI model: which one reads your entries, and whether the cloud may step in, stays as it is on this server.

### Back Up Before You Upgrade
This version changes your database the first time it starts: it adds "Earlier versions" to History, an owner, and the settings under **Server**. Make a backup first.

Run the commands below on the machine that runs Notebook. They are for `docker-compose.yml`. With another file, replace the two container names:

| You use | Database | Backend |
|---|---|---|
| `docker-compose.yml` | `diary-postgres` | `diary-backend` |
| `docker-compose.nas.yml` or Portainer | `diary-db` | `diary-backend` |
| OpenMediaVault | `notebook-db` | `notebook-backend` |

If you changed the database user or name, replace `diary_user` and `diary_db` too.

```bash
docker exec diary-postgres sh -c "rm -f notebook.dump check.dump; pg_dump -U diary_user -d diary_db -Fc -f notebook.dump"
docker cp diary-postgres:notebook.dump .
docker cp notebook.dump diary-postgres:check.dump
docker exec diary-postgres sh -c "cmp notebook.dump check.dump && pg_restore -f /dev/null check.dump && echo The backup is good."
```

**Go on only if the last line says `The backup is good.`** The backup is the file `notebook.dump` in the folder you are in. Copy it somewhere safe. It holds your whole diary, and anyone who has it can read it. API keys saved in Settings are in it too, encrypted with `JWT_SECRET`.

### Upgrade
This version needs Docker 20.10 or newer. `docker version` shows which one you have.

**Two lines have to be in your settings before the new version starts:**

```env
DIARY_TIMEZONE=Asia/Kolkata
OWNER_EMAIL=you@example.com
```

- **`DIARY_TIMEZONE`:** until now the app counted days in UTC, so something you wrote at 2 in the morning could sit on the day before. The upgrade gives every old entry its day once, and **this cannot be changed later**. Without the line, days stay in UTC. If the name is misspelled, the app does not start and says so in its log, and nothing has changed. Correct the name and run your command again.
- **`OWNER_EMAIL`:** needed only if several people use your Notebook. Without it, the person who has been writing in it the longest becomes the owner. See [The Owner and Sign-Up](#the-owner-and-sign-up).

**Your settings may do more than before.** `v0.1.6` ignored some lines in `.env`, and they count now: `CHAT_MODEL` and `MEM0_TELEMETRY`, with `docker-compose.yml` also `OPENAI_BASE_URL`, `EMBEDDING_MODEL` and `JWT_SECRET`. Look through the file and remove what you do not want.

**Does something update your images by itself,** such as Watchtower? Stop it first, or it may start the new version before these lines are there.

Then follow the steps for your setup. **Do not skip the backup.**

#### `docker-compose.yml`
The app runs from the downloaded folder, so `git pull` alone can already start the upgrade. Keep this order.

1. Make the backup described above.
2. See whether you have changed files that belong to Notebook:
   ```bash
   git status --short
   ```
   If no line starts with ` M`, go on with step 3. If ` M docker-compose.yml` is there, `git diff docker-compose.yml` shows your changes. Move them out of the file, while Notebook keeps running:
   - **A `JWT_SECRET` of your own:** put it into `.env`. Replace the `JWT_SECRET` line that is there, because with two lines the last one counts. Nobody has to sign in again.
   - **A folder for the database:** put it into `docker-compose.override.yml`, as shown under [NAS Deployment](#nas-deployment-openmediavaultsynologyqnap). **Without this step the diary would look empty.**
   - **Anything else** goes into the same file, in the same shape. For `ports`, write `ports: !override`, or the old ones are used too. This needs Docker Compose 2.24.4 or newer; `docker compose version` shows yours.

   Then put the original back and check that your folder is still named:
   ```bash
   git restore docker-compose.yml
   docker compose config
   ```
   If other files are listed with ` M`, keep a copy of them and restore them the same way.
3. Stop the backend: `docker compose stop backend`
4. Add the two lines to `.env`.
5. Get the new version: `git pull`. If it reports an error, nothing has changed: `docker compose start backend` starts the old version again.
6. Start it: `docker compose up --build -d`

If your `.env` already had a `JWT_SECRET` that was not in use, everyone signs in again once.

#### `docker-compose.nas.yml`
The old compose file does not pass the two lines on. **Get the new file before the new images.**

1. Make the backup described above, and add the two lines to `.env`.
2. Get the new compose file and compare it with yours:
   ```bash
   cp docker-compose.nas.yml my-old-compose.yml
   curl -fL -o docker-compose.nas.yml https://raw.githubusercontent.com/the-anup-das/smart-diary/main/docker-compose.nas.yml
   diff my-old-compose.yml docker-compose.nas.yml
   ```
   If you had changed something, such as the folder of the database, make the same change in the new file. **Otherwise the diary would look empty.** If you had added a Qdrant to it, also set `QDRANT_HOST` in `.env` to the name of that service: without it, the long-term memory is now off.
3. Get the new images and start them:
   ```bash
   docker compose -f docker-compose.nas.yml pull
   docker compose -f docker-compose.nas.yml up -d
   ```

#### Portainer
The old stack does not pass the two lines on. **Update the stack's text before the images, or together with them. Do not only pull new images:** your old entries would get their days in UTC for good.

1. Make the backup described above. Then open **Stacks** and your stack.
2. **If the stack has an Editor tab:**
   - Copy its text somewhere, and replace it with the new [`docker-compose.nas.yml`](./docker-compose.nas.yml). Make your own changes again, such as the folder of the database.
   - Under **Environment variables**, add `DIARY_TIMEZONE`, and `OWNER_EMAIL` if you need it. If you had added a Qdrant, also add `QDRANT_HOST` with the name of that service.
   - Select **Update the stack**. If it offers to pull the images again, turn that on.
3. **If the stack comes from Git:**
   - Under **Edit stack settings**, add the same variables. Leave **Redeploy** off, and save.
   - Select **Pull and redeploy**, turn on **Re-pull image and redeploy**, and select **Update**. This gets the new text and the new images together.

#### OpenMediaVault
1. Make the backup described above, and add the two lines to `notebook.env`. If it says `VERSION=v0.1.6` or another number, change that to `VERSION=latest`.
2. Get the new compose file and compare it with yours:
   ```bash
   cp compose.yaml my-old-compose.yaml
   curl -fL -o compose.yaml https://raw.githubusercontent.com/the-anup-das/smart-diary/main/deployment/omv/compose.yaml
   diff my-old-compose.yaml compose.yaml
   ```
   Make your own changes again, such as other folders.
3. Get the new images and start them:
   ```bash
   docker compose --env-file notebook.env pull
   docker compose --env-file notebook.env up -d
   ```

#### After the Upgrade
**Each day now has one entry**. If a day had several, the one saved last stays. If they were saved within a minute of each other, the longest stays. The others are not lost: in **History**, open the entry and look under **Earlier versions**.

**The local model is now one for the whole server.** Until now, each person could enter an address of their own.
- If the owner used one, it becomes the address for everyone.
- Everyone else who had one now uses the server's. Until the owner sets an address and a model under **Settings > Server**, their AI features show an error when that server does not answer, and their requests do not go to the cloud model instead. **The long-term memory is separate:** the cloud provider that indexes it still receives their entries, chat questions, decision topics and the start of a reset's entry, until the memory [has its own server](#keep-the-long-term-memory-local).
- Look at the log with `docker logs diary-backend`, or `notebook-backend` on OpenMediaVault. If it says that the owner's own local AI address is not used, enter that address under **Server**.

**The cost estimate is hidden** until the owner enters prices under **Server**.

**An old file with diary text:** the memory library kept recent entries as plain text in `~/.mem0/history.db`. In a container, Notebook empties this file at the first start. If you run the backend without Docker, the log names the file. Delete it, unless another program of yours uses mem0.

### Go Back to the Previous Version
Go back to `v0.1.6`, with **both** the backend and the frontend. Some other releases do not exist for both.

> [!WARNING]
> `v0.1.6` knows neither **Local** nor the settings under **Server**. **It sends everyone's text to one cloud provider,** also for people who chose Local. Some pages do this as soon as they are opened, and neither an empty key nor **Pause AI Analysis** stops it. The first step below for your setup says how to send it to your own server instead.
>
> Anyone who can open `v0.1.6` can also sign up, even if you closed sign-up.

#### `docker-compose.yml`
On `v0.1.6` this setup passes on only your OpenAI key. It ignores the other lines in `.env` and **always sends to api.openai.com, even if `OPENAI_BASE_URL` in `.env` names your own server.** It also signs sessions with a secret that everyone can look up. The file below corrects both.

1. Add this to `docker-compose.override.yml`, or create the file in the same folder. Enter your server's address, as an IP address, and your model's name. **Leave out the first two lines after `environment` only if your text may go to OpenAI.**
   ```yaml
   services:
     backend:
       environment:
         - OPENAI_BASE_URL=http://192.168.1.20:1234/v1
         - CHAT_MODEL=name-of-your-model
         - MEM0_TELEMETRY=false
         - JWT_SECRET=${JWT_SECRET:-super-secret-diary-key-you-should-change}
     frontend:
       environment:
         - JWT_SECRET=${JWT_SECRET:-super-secret-diary-key-you-should-change}
   ```
   If the file already has a part for your database folder, keep it: there is only one `services:` line, and `db:` stands below it next to `backend:`.
2. Go back:
   ```bash
   docker compose stop backend
   git checkout v0.1.6
   docker compose up --build -d
   ```
   Git answers with a long note about a "detached HEAD". That is normal here.

**To return to the new version,** take the `backend` and `frontend` parts out of `docker-compose.override.yml` again, but leave a `db` part in. Then run the same three commands with `git checkout main` as the second one.

#### The Other Setups
1. Add or change these lines in your settings: `.env`, `notebook.env`, or the stack's environment variables. The compose file has to be the new one from the upgrade.
   ```env
   VERSION=v0.1.6
   OPENAI_BASE_URL=http://192.168.1.20:1234/v1
   CHAT_MODEL=name-of-your-model
   ```
   The last two send the text to your own server. Leave them as they are only if it may go to the provider they name.

   With `docker-compose.nas.yml` or Portainer, and no Qdrant of your own, add this line too:
   ```env
   QDRANT_HOST=qdrant
   ```
   It keeps the memory off. Without it, `v0.1.6` builds one inside its container, keeps entries and facts there as text, and sends entries to the provider for indexing.
2. Start it:
   - **`docker-compose.nas.yml`:** `docker compose -f docker-compose.nas.yml up -d`
   - **OpenMediaVault:** `docker compose --env-file notebook.env up -d`
   - **Portainer:** **Update the stack**. For a stack from Git, turn on **Redeploy** when you save the variables.

**To return to the new version,** set `VERSION=latest`, **change `OPENAI_BASE_URL` and `CHAT_MODEL` back to what they were**, take out the `QDRANT_HOST` line if you added it, and start it the same way.

#### On the Previous Version
Reload every open page of the app.

You may have to sign in again. Your entries stay. The earlier versions, the owner and everything saved under **Server** are there again when you upgrade. While you are on `v0.1.6`, write only the current day's entry. **Do not fill in past days or import an archive:** that version would file those entries under today, and saving today's entry can then fail.

### Restore a Backup
You only need this if the diary itself is wrong. It puts back the diary as it was when you made the backup. What you wrote or changed under **Server** since then is not in it, but it is kept too: nothing below deletes your current diary.

Run this in the folder that holds `notebook.dump`:

```bash
docker stop diary-backend
docker cp notebook.dump diary-postgres:restore.dump
docker exec diary-postgres sh -c "
  set -e
  trap 'rm -f restore.dump' EXIT
  rm -f before-restore.dump
  pg_restore -f /dev/null restore.dump
  pg_dump -U diary_user -d diary_db -Fc -f before-restore.dump
  pg_restore -f /dev/null before-restore.dump
  dropdb -U diary_user --if-exists diary_db_new
  createdb -U diary_user diary_db_new
  pg_restore -U diary_user -d diary_db_new --exit-on-error restore.dump
  psql -U diary_user -d diary_db_new -c 'select count(*) as entries_in_the_backup from journal_entries'
  psql -U diary_user -d postgres -v ON_ERROR_STOP=1 -1 -c 'alter database diary_db rename to diary_db_old' -c 'alter database diary_db_new rename to diary_db'
  echo The backup is restored.
"
docker cp diary-postgres:before-restore.dump .
```

It checks the backup, makes a second one of the diary as it is now (`before-restore.dump`), and only then switches. **If you do not see `The backup is restored.`, nothing was switched** and your diary is as it was. Start the backend again with `docker start diary-backend`.

If you do see it, start the version you want: `v0.1.6` as described above, or the new version, which upgrades the restored diary again. Open the app and check your entries.

**Something is wrong?** The diary from before is still there, under the name `diary_db_old`. Stop the backend and switch back:

```bash
docker stop diary-backend
docker exec diary-postgres psql -U diary_user -d postgres -v ON_ERROR_STOP=1 -1 -c "alter database diary_db rename to diary_db_restored" -c "alter database diary_db_old rename to diary_db"
docker start diary-backend
```

**Everything is right?** Once you are sure, remove the old one. You cannot restore a second time before this:

```bash
docker exec diary-postgres dropdb -U diary_user diary_db_old
```

---

## 📁 Project Structure
- `backend/routers/analyze.py`: the Save & Reflect analysis, energy dashboard endpoints, and the stimulation and cognition signal extraction.
- `backend/routers/insights.py` and `backend/wellbeing.py`: Insights aggregation, the Wellbeing Profile axes, 28-day patterns.
- `backend/routers/calm.py` and `backend/skills/three_minute_reset/`: the 3-Minute Reset sessions and its planner prompt.
- `backend/routers/focus.py`: the Focus Reset overview, plans, urges and check-ins, plus the Mind Fitness summary, builders and guide.
- `backend/skills/decision_agent.py`: the LangGraph Swarm engine.
- `backend/memory_service.py`: Mem0 and Qdrant integration. `backend/forgetting.py` removes the memories of deleted accounts, also after a restart.
- `backend/server_settings.py`, `backend/ownership.py` and `backend/egress.py`: the owner's settings, who the owner is, and the list of what leaves the network.
- `backend/alembic/versions/`: schema migrations, applied automatically at startup.
- `backend/tests/`: offline API tests (`cd backend && python -m pytest tests -q`).
- `frontend/src/components/diary/`: the editor, feedback view, templates, voice recorder and the Tab word-completion extension.
- `frontend/src/components/calm/`, `frontend/src/components/focus/`: the reset overlay, practice card, urge surfing, the Mind Fitness panel and Focus pages.
- `frontend/src/components/insights/`: charts, the Wellbeing radar, heatmap, weekly rhythm and trend cards.
- `frontend/src/app/(dashboard)/decisions/[id]/page.tsx`: unified Dynamic Swarm UI.

---

## 🤝 Contributing
Contributions are welcome! Please see [CONTRIBUTING.md](./CONTRIBUTING.md).

---

## 🏷️ Keywords

self-hosted journal, AI diary, private journaling app, mood tracker, mental health journal, CBT journaling, cognitive reframing, overthinking, rumination, mindfulness, dopamine detox, digital wellbeing, screen time, brain rot, brain fog, attention span, focus, deep work, digital detox, doomscrolling, short-form video, cognitive fitness, habit tracker, streaks, voice journaling, Whisper, chat with your notes, RAG, LangGraph, mem0, Qdrant, Next.js, FastAPI, PostgreSQL, Docker, NAS, Raspberry Pi, Ollama, local LLM, privacy-first AI, Day One alternative, Obsidian alternative for journaling.

## 📄 License
MIT License. See [LICENSE](./LICENSE) for details.

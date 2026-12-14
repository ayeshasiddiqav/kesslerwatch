# KesslerWatch

**Every close approach, caught days ahead.**

A real-time space debris tracking and collision-avoidance platform that screens the full public satellite catalog, predicts collision risk with AI, and plans the cheapest safe manoeuvre.

> 🏆 **Winner, 1st place** at KLETECH Hackfest 2026, KLE Technological University, Hubballi (October 2026).

![Python](https://img.shields.io/badge/Python-backend-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-frontend-000000?logo=nextdotjs&logoColor=white)
![React](https://img.shields.io/badge/React-UI-61DAFB?logo=react&logoColor=white)
![Three.js](https://img.shields.io/badge/Three.js-3D_globe-000000?logo=threedotjs&logoColor=white)
![scikit-learn](https://img.shields.io/badge/scikit--learn-AI_model-F7931E?logo=scikitlearn&logoColor=white)
![SGP4](https://img.shields.io/badge/SGP4-orbit_propagation-5C6BC0)
![SQLite](https://img.shields.io/badge/SQLite-database-003B57?logo=sqlite&logoColor=white)
![Telegram](https://img.shields.io/badge/Telegram-alerts-26A5E4?logo=telegram&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-yellow)

KesslerWatch propagates ~32,000 tracked objects with SGP4, screens protected satellites against the whole catalog for close approaches, estimates collision probability, and recommends the smallest along-track burn that brings the risk down. An AI model trained on ESA's Kelvins Collision Avoidance Challenge data gives an early warning days before the time of closest approach (TCA), and a physics check confirms it before anything is recommended. Built for Hackfest PS 1C.

![KesslerWatch Sentinel view: alert list, close-up at TCA and decision card](docs/screenshots/encounter/inset-and-board.png)

## Table of contents

- [Features](#features)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [Retraining the model](#retraining-the-model)
- [Tests](#tests)
- [Project structure](#project-structure)
- [Data sources](#data-sources)
- [KPIs: Hackfest PS 1C](#kpis-hackfest-ps-1c)
- [License](#license)

## Features

- **Live 3D globe**: every catalogued object propagated in a Web Worker and drawn on an interactive Earth, with a time dock (1× to 1000×), orbit shells, a selected-orbit trace and an "Above me" view of passes over your location.
- **Conjunction screening**: KD-tree neighbour search at 60 s steps across the catalog, refined to 1 s for candidate pairs, with collision probability (Pc) from an isotropic covariance derived from TLE age.
- **Sentinel**: an hourly background watch over a 42-satellite watchlist. Alerts move through *New → Watch → Confirmed GO → Resolved*, can be replayed from real events, and can optionally be pushed to Telegram.
- **Two-stage alerting**: stage 1 is an AI early flag tuned for ≥ 95% recall; stage 2 recommends action only when physics confirms the risk.
- **Avoidance planning**: optimal along-track burn per lead time, a true-scale close-up of the encounter, and the fuel cost of the manoeuvre (including the return burn).
- **Launch fuel calculator**: Δv budget and propellant estimates from real launch sites, including Earth-rotation gain or penalty for the target inclination.
- **Model and About tabs**: measured KPIs, calibration and the reasoning behind every design choice, shown in the app.
- **Space weather and re-entry**: NOAA solar flux and Kp index feeding a re-entry heuristic.

## Screenshots

| Encounter close-up (true scale) | Fuel: launch budget |
|---|---|
| ![Encounter zoom at true scale](docs/screenshots/encounter/zoom-true-scale.png) | ![Launch fuel calculator](docs/screenshots/fuel/fuel-launch.png) |
| **Launch sites** | **Model tab** |
| ![Launch site pins and card](docs/screenshots/launch-sites/pins-and-card.png) | ![Model tab with KPIs](docs/screenshots/model-about/model-after.png) |
| **Avoidance paths on the globe** | **Fuel: in-orbit manoeuvre** |
| ![Avoidance paths](docs/screenshots/fuel/globe-paths-focus.png) | ![In-orbit fuel breakdown](docs/screenshots/fuel/fuel-in-orbit.png) |

## Architecture

```
┌──────────────────────────────┐        HTTP / SSE        ┌──────────────────────────────────┐
│ frontend/  (Next.js, R3F)     │ ───────────────────────▶ │ backend/  (FastAPI)              │
│  3D globe, HUD, tabs          │                          │  orbit.py      catalog + SGP4    │
│  Web Worker: SGP4 propagation │ ◀─────────────────────── │  risk.py       screening, Pc     │
└──────────────────────────────┘                          │  ml.py         AI risk model     │
                                                          │  decision.py   Go / No-Go rules  │
                                                          │  maneuver_opt  avoidance burns   │
                                                          │  sentinel.py   hourly watch, DB  │
                                                          │  launch_fuel   launch Δv budget  │
                                                          └──────────────────────────────────┘
```

## Getting started

### Prerequisites

- Python 3.11
- Node.js 20+ and npm
- A free [Space-Track](https://www.space-track.org/auth/createAccount) account and an [N2YO](https://www.n2yo.com/api/) API key

### Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env               # then fill in your credentials
uvicorn main:app --reload --port 8000
```

The API runs at `http://localhost:8000` (interactive docs at `/docs`). The catalog downloads in the background on first start.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. The backend allows CORS from this origin only.

## Configuration

Backend settings live in `backend/.env` (copy from [`backend/.env.example`](backend/.env.example)):

| Variable | Required | Purpose |
|---|---|---|
| `SPACETRACK_USER`, `SPACETRACK_PASS` | Yes | Space-Track login for the catalog and SATCAT |
| `N2YO_API_KEY` | Yes | "Above me" and visual passes |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | No | Sentinel notifications; nothing is sent if either is missing |
| `SENTINEL_DISABLED` | No | Set to `1` to turn off the hourly Sentinel screening |

Frontend: set `NEXT_PUBLIC_API_URL` if the API is not at `http://localhost:8000`.

## Retraining the model

The trained models are committed in `backend/models/`, so the app runs without the training data. To retrain or re-measure:

1. Download the dataset from the [ESA Kelvins Collision Avoidance Challenge](https://kelvins.esa.int/collision-avoidance-challenge/) and extract it to `backend/data/kelvins/kelvins_competition_data/`.
2. Install the training dependencies and run:

```bash
cd backend
pip install -r requirements-train.txt
python ml.py train            # rebuild models/ and metrics.json
python ml.py throughput       # re-measure screening throughput
python ml.py decision-kpis    # recompute Go / No-Go KPIs
pip install -r requirements-lstm.txt && python ml.py lstm   # optional LSTM benchmark
```

## Tests

```bash
cd backend
python test_launch_fuel.py    # or: pytest
```

## Project structure

```
backend/
  main.py              FastAPI app and routes
  orbit.py             catalog download, SGP4 propagation, passes
  risk.py              conjunction screening, Pc, re-entry heuristic
  ml.py                AI risk model: training, evaluation, inference
  decision.py          Go / No-Go decision rules
  maneuver_opt.py      avoidance-burn optimisation
  sentinel.py          background watch, alerts, replay (SQLite)
  watchlist.py         protected-satellite watchlist
  launch_fuel.py       launch Δv and propellant budget
  data_static/         launch sites
  models/              trained models and measured metrics
frontend/
  app/                 Next.js app router entry
  components/          scene (3D), hud (panels), tabs
  lib/                 API client, orbit maths, simulation clock
  public/              textures, logo, propagation worker
docs/screenshots/      images used in this README
```

## Data sources

- [CelesTrak](https://celestrak.org) and [Space-Track](https://www.space-track.org): TLE catalog and SATCAT
- [N2YO](https://www.n2yo.com): satellite passes
- [NOAA SWPC](https://www.swpc.noaa.gov): solar flux and geomagnetic index
- [ESA Kelvins](https://kelvins.esa.int/collision-avoidance-challenge/): conjunction data messages for model training

---

## KPIs: Hackfest PS 1C

KesslerWatch is evaluated on the four KPIs defined in the problem statement. All values are measured, not estimated by hand, and are stored in `backend/models/metrics.json` and shown in the app's **Model** tab.

### KPI scorecard

| KPI | Problem statement target | KesslerWatch result | Status |
|---|---|---|---|
| **1. Brier score (calibration)** | A 1-in-10,000 predicted risk should happen about 1 in 10,000 times; beat the baseline | **0.0084** vs 0.0298 baseline (held-out); 0.0498 vs 0.0452 (ESA official test) | Met on held-out; close on official test |
| **2. Hit / miss rate** | > 95% recall on high-risk events while reducing false alarms | **96.0% recall** (144 / 150, ESA official test); false alerts **21.3% → 3.1%** with two-stage alerting | Met |
| **3. Lead time** | Flag genuine risks 3–7 days before TCA | **93% recall at ≥ 3 days**, **92% at 5+ days** (ESA official test) | Met |
| **4. Throughput** | Screen the full catalog in minutes, not hours | 1 satellite vs ~32,000 objects: **~33 s**; 42-satellite watchlist: **~74 s**; all-vs-all: ~1.3 h (est.) | Met for monitored satellites |

### KPI 1: Brier score (calibration)

**What it measures:** how close predicted probabilities are to what actually happened. Lower is better.

```
Brier = mean( (predicted probability − actual outcome)² )
```

| Model | Held-out (1,779 events, 19 high-risk) | ESA official test (2,167 events, 150 high-risk) |
|---|---|---|
| KesslerWatch live model | **0.0084** | 0.0498 |
| KesslerWatch full model | 0.0078 | 0.0467 |
| Baseline (final risk = latest risk) | 0.0298 | 0.0452 |

Probabilities are calibrated with isotonic regression on a separate validation split. The official test set contains about 7× more high-risk events than training data, which explains the small gap there.

### KPI 2: Hit / miss rate

**Recall** = high-risk events caught ÷ all high-risk events.
**False-alert rate** = safe events flagged ÷ all safe events.

| Level | Recall | False-alert rate |
|---|---|---|
| Stage 1: AI early flag | **96.0%** | 21.3% |
| Stage 2: WATCH or above (physics-confirmed) | 76.7% | **3.1%** |
| Pc ≥ 10⁻⁵ alone (reference) | 34.0% | 1.1% |
| Baseline (latest risk) | 77% | 3.1% |

*ESA official test set. The alert threshold is chosen on validation data to give ≥ 95% recall.*

**Why two stages:** Stage 1 keeps nearly every real threat under observation. Stage 2 recommends action only when physics confirms the risk. Alerts must also persist across data updates to reach CONFIRMED GO, and close automatically when risk drops.

### KPI 3: Lead time

Performance when the prediction is made a given number of days before TCA (ESA official test, live model):

| Prediction made | Recall | Brier |
|---|---|---|
| ≥ 2 days before TCA | 96% | 0.050 |
| ≥ 3 days | 93% | 0.055 |
| ≥ 4 days | 93% | 0.053 |
| 5+ days | 92% | 0.050 |

Baseline recall over the same rows: 75–80%. Earlier warning allows smaller burns: along-track shift ≈ 3 × Δv × time, so doubling the warning time halves the burn needed.

### KPI 4: Throughput

Measured on a single CPU core, 72-hour screening window:

| Task | Time |
|---|---|
| One satellite vs full catalog (~32,000 objects) | ~33 s |
| Sentinel watchlist (42 satellites vs full catalog) | ~74 s |
| Full all-vs-all screening | ~1.3 h (estimated, down from ~200 h before KD-tree screening) |

**How:** KD-tree neighbour search at 60-second steps, shared propagation across all watched satellites, then 1-second refinement only for candidate pairs.

### How KPIs were measured

- **Data:** ESA Kelvins Collision Avoidance Challenge CDMs (2015–2019).
- **Split:** 60 / 20 / 20 train / validation / held-out, **split by event** so no approach appears in both training and testing.
- **Official test:** ESA's own test set, never used for training or tuning.
- **Baseline:** "final risk = latest known risk", the standard reference used in the ESA challenge.
- **Throughput:** timed directly in the backend; re-run with `py -3.11 ml.py throughput`.

## License

Released under the [MIT License](LICENSE). © 2026 The Invariants.

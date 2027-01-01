# F1 Pit Wall

Watch a Formula 1 race the way a team does. The page shows live timing or replays an old race lap by lap, with a track map, car telemetry and tyre history. Beside it, a strategy panel says when a driver should stop, how likely a safety car is, and how the race could end if the driver stops now.

![Live and old races feed one race state. Simulated race endings and a trained agent advise when to stop](figures/overview.png)

By [Than Tue Minh](https://thanminh24.github.io).

## 1. Install

You need Python 3.12 with [uv](https://docs.astral.sh/uv/), and Node.

```bash
git clone https://github.com/thanminh24/f1-tracking-strategy.git
cd f1-tracking-strategy
cd backend && uv sync && cd ..
cd frontend && npm install && cd ..
```

## 2. Race data

No race data is in the repo. The page loads an old race when you open it, or you can load races first. Strategy advice also needs each circuit measured once from its races:

```bash
make ingest ARGS="--year 2024 --round 1"      # one race weekend
make ingest-backfill                          # every race since 2024, 20 to 60 minutes
make calibrate-all                            # measure the circuits
```

| Source | Used for | Account |
|---|---|---|
| [OpenF1](https://openf1.org) | Old races, track maps, telemetry | none |
| Formula 1 through [FastF1](https://github.com/theOehrly/Fast-F1) | The same, with more detail | F1TV login since October 2026. Without one the app uses OpenF1 |
| Formula 1 live timing | Races happening now | none for 14 of 17 topics. Car telemetry, car positions and the title forecast are held back |

## 3. Run

```bash
make dev       # page on http://localhost:3000, server on http://localhost:8000
make test
make lint
make check    # tests, page build and page checks together
```

`docker compose up --build` starts a smaller version with live timing only. The list of server addresses is at http://localhost:8000/docs.

| Setting | Meaning | Default |
|---|---|---|
| `F1_DATA_DIR` | Folder for races and models | `./data` |
| `CORS_ORIGINS` | Web addresses that may call the server | `http://localhost:3000` |
| `F1_ENABLE_ARCHIVE` | Old races and replay | `1` |
| `F1_PREDICTIONS` | Strategy advice | `1` |
| `F1_ENABLE_WHATIF` | The "what if he stops now?" form | `1` |
| `F1_USERNAME`, `F1_PASSWORD` | Your own F1TV login, read by FastF1 | none |

Train the models again:

```bash
make train-models                                        # safety car and stop habits
make train-ppo ARGS="--season 2024 --circuit Sakhir"     # the agent of one circuit
```

## 4. Results

One agent was trained for each circuit, and compared with the best fixed plan in simulated races. The number is the average finishing place, so lower is better.

| Circuit | Agent | Best fixed plan |
|---|---:|---:|
| Sakhir | **3.4** | 7.6 |
| Monaco | **6.2** | 11.2 |
| Montréal | 10.3 | **9.1** |
| Silverstone | 15.3 | **8.2** |

- The agent is better at 22 of 24 circuits.
- It was trained in the same simulator that tests it. This shows that it learned the simulator, not that it would win a real race.
- The model of when teams stop has an AUC of 0.70 on later races. A simple baseline has 0.65, and 0.5 is a coin toss.
- A second agent with a memory was tried for Barcelona. It was not better, so the page does not use it.

## 5. Code layout

```text
backend/src/f1_strategy/feeder/      live timing
backend/src/f1_strategy/ingestion/   loading old races
backend/src/f1_strategy/archive/     queries on old races, with DuckDB and Parquet
backend/src/f1_strategy/replay/      playing an old race again
backend/src/f1_strategy/sim/         the race simulator
backend/src/f1_strategy/strategy/    agents, safety car risk, predictions
backend/src/f1_strategy/api/         the server, FastAPI
backend/tests/                       tests
frontend/                            the page, Next.js
data/models/                         the trained models, about 4 MB
```

## Known limits

- The agent often advises stops that a real team would not make, and it knows only the 2024 circuits.
- At the end of a replay, cars that retired or were lapped are all shown as OUT.
- On a phone the race page is wider than the screen.
- Live timing can only be seen while a session is running.
- The test tool has three known security notices. It is not part of the running app.

## Credit

- The track map and the live page come from [F1 Dash](https://github.com/slowlydev/f1-dash) v4.0.6, AGPL-3.0.
- Race data: [FastF1](https://github.com/theOehrly/Fast-F1) and [OpenF1](https://openf1.org). Circuit outlines: [MultiViewer](https://multiviewer.app).
- This is an unofficial project. Formula 1, F1 and the team names belong to their owners.

## License

[AGPL-3.0](LICENSE)

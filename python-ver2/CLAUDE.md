# Rule-driven pygame platformer

Mechanics come from rules (`TRIGGER & TRIGGER -> EFFECT, EFFECT`), not code.
`python engine.py [-w <world>] [-p]` (pygame 2.6). In game: P worlds, R reload, Esc quit.

## Testing
- Smoke tests only: headless (`SDL_VIDEODRIVER=dummy`), load each touched world,
  run a few hundred frames. **No gameplay tests**; tell the user what to playtest.
  Unit-level checks of single functions only when the user okays them.
- Before claiming "X is just Y", check both implementations (pixel vs grid,
  sprite sizes, cross-frame state) and state any difference.

## Files
- World = folder with `level.txt` + `RULES.txt`: base = this directory, others in `worlds/`:
  `moon` (low gravity, bouncing grenades), `runner` (auto-run, bricks, forgiving spikes),
  `bounce` (ride turret orbs), `crates` (push-block), `maze` (dots/ghosts), `swarm` (top-down survival).
- `RULES.txt` files are the user's: preserve edits and comments. The base header is
  the vocabulary reference; keep it in sync with `rules.py`.
- `level.txt`: `#` tile, `.` empty, letters via `LEGEND X: type` (built in P, G, F), `//` comments, one player.
- `rules.py`: parser, matcher, vocabulary (`@trigger`/`@effect`; annotations drive load-time checks).
- `engine.py`: engine, sprite library (`SPRITES`), worlds menu.
- `docs/RULES_REFERENCE.md` (world-author reference) and `docs/sprites.png` (sprite sheet):
  keep in sync with `rules.py` / `SPRITES` like the base header.
- `base_plat.py`: frozen original. **Never modify.**

## Engine
- `Game.update()`: `sense()` (hitbox overlap; tiles within 1px of the sprite rect) →
  rules (player first) → remove dead (dead player resets) → `move()` (physics or STEP glide) → spawns join.
- Section options (`parse_options`): `sprite=`, `hitbox=`, `tile`, `solid=0|1`, `hud=`.
  `#` is `_tile`. Solid entities block `cell_solid` and pixel movers.
- Grid: a glider occupies its target cell (`step_cell`, `occupied_cell`). `BLOCKED` =
  solid neighbor cell and `front_gap() <= 1` (at rest and lined up counts as 0).
- `facing` (±1) is the sprite's side for WALK/SPAWN; `face_dir` is FACING (four ways).
  `Call.resolve` maps `FACING` to self's `face_dir`, even inside `e(...)`.
- `FROM(e, dir)` compares e's `prev_*` edges (one frame back) with our hitbox. Don't
  change it; worlds work around it (bounce's `bounced` cooldown).
- `BECOME`: keeps vars/timers, age = -1 so START reruns; `RuleSet.run` stops when kind changes.
- `WIN` sets `Game.won` (update freezes, banner).
- Feel: `COYOTE type: n` (default `COYOTE_FRAMES` for player, 0 others; `Game.coyote_for`).
  Presses buffer per BIND name (`Input.pending`) until a firing rule uses them;
  `BUFFER a b: n` sets lifetime + one shared slot. Feed input via `Input.press()`.
- `load_world()` validates first; on error it keeps the current world.

## Rule semantics
- Lowercase names in entity slots are variables, bound left to right by `COLLIDE`,
  `NEAR`, `NEAREST`, `OWNER`, `AT`; `self` is always bound; `v(X)` applies X to v.
- A rule finds all matches first, then runs effects once per match (a `READY` guard
  doesn't stop multiple hits in one frame).
- Vars: `_` built-ins in `BUILTIN_VARS`; others in `ent.vars`, default 0. Y is up-positive.
- Rules run top to bottom; a dead entity skips the rest.
- To insert rules programmatically, match the whole `\n[section]\n` line.

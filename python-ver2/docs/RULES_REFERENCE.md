# Writing a world: reference

A world is a folder with two text files:

- `level.txt`: the map.
- `RULES.txt`: every behavior, written as rules.

The base world lives in the project folder. Other worlds go in `worlds/<name>/`.
Run one with `python engine.py -w <name>`. In the game, **R** reloads both files
and restarts, **P** opens the world list, and **Esc** quits. If a file has an
error, the game prints its line number and keeps the world that was loaded.

Units are pixels and frames (60 frames a second). A tile is 32 px.

---

## 1. level.txt

```
// a comment (only at the start of a line)
LEGEND C: coin            // letter C places entity type "coin"
LEGEND L: lava            // a letter can place a tile type too
########......
#P..C....G..L#
##############
```

| Char | Meaning |
|---|---|
| `#` | plain tile (type `_tile`, sprite `ground`) |
| `.` | empty (spaces are padded to `.`) |
| `P` `G` `F` | built in: `player`, `walker`, `flyer` |
| any other letter | needs a `LEGEND X: type` line |

The map needs exactly one player.

---

## 2. RULES.txt: top-level lines

| Line | Meaning |
|---|---|
| `# text` | comment (`#` anywhere on a line starts one) |
| `BIND name: KEY KEY ...` | names a button. Keys use pygame names: `LEFT`, `A`, `SPACE`, `RETURN`, `LSHIFT` ... |
| `BUFFER name name ...: frames` | how long a press waits for a rule that uses it (default 6). The listed names share one slot, so a new press cancels the others' waiting presses. |
| `COYOTE type type ...: frames` | frames a type still counts as `ON_GROUND` after walking off a ledge (default: player 6, others 0) |
| `[type]` or `[type: options]` | starts the rules for an entity type |
| `TRIGGER & TRIGGER -> EFFECT, EFFECT` | a rule |

### Section options

`[name: option, option=value, ...]`

| Option | Applies to | Meaning |
|---|---|---|
| `sprite=NAME` | all | art from the sprite library (section 3). Default: the sprite with the type's own name, else a pink square. |
| `hitbox=N` | entities | hitbox size compared with the sprite, centered: `0.5` is half size, `1.2` is 20% bigger |
| `tile` | — | makes this a tile type: it sits in a grid cell, never moves, and has no rules |
| `solid=0` / `solid=1` | both | tiles are solid by default (`0` = you can pass through them, but they are still touched). Entities are not solid by default (`1` = they block STEP, BLOCKED and pixel movers). |
| `hud=var var ...` | entities | shows these vars of the first live entity of this type on the HUD |

`[_tile: sprite=NAME]` reskins the plain `#` tiles. `sprite=` is the only option it takes.

Examples: `[chaser: sprite=walker, hitbox=0.6]`, `[lava: tile, solid=0]`,
`[crate: solid=1]`, `[player: hud=score hp]`.

---

## 3. Sprite library

![all sprites](sprites.png)

A type uses the sprite with its own name. Add `sprite=` to use a different one.

- **Animation** loops all the time, timed from the entity's age. It can't be
  started by a rule. To switch looks, `BECOME` a type with other art.
- **Facing:** sprites marked ↔ are mirrored when the entity faces left. All
  others look the same both ways.
- **Offset** shifts the sprite inside its cell when the level places it (so a
  coin sits in the middle of its cell). A spawned entity ignores the offset:
  it appears in front of its spawner.
- **Tiles** show only the first frame. A sprite with a *top* frame draws it
  when nothing solid is above.

| Sprite | Size | Frames | Notes / meant for |
|---|---|---|---|
| `player` | 24×30 | 1 ↔ | the hero, with a blaster |
| `walker` | 32×32 | 2 | ground enemy, hitbox 0.7 |
| `flyer` | 32×28 | 2 | flying enemy, hitbox 0.7 |
| `slime` | 28×20 | 2 | hopping blob, hitbox 0.7 (frame 2 is squashed) |
| `turret` | 28×28 | 1 ↔ | stationary shooter, hitbox 0.7 |
| `ghost` / `scared` | 26×28 | 2 | maze chaser, red / blue |
| `bullet` | 10×4 | 1 | fast shot |
| `orb` | 18×18 | 2 | slow glowing shot |
| `spark` | 8×8 | 1 | small shot or particle |
| `bomb` | 20×22 | 2 | lit bomb with a flickering fuse |
| `explosion` | 32×32 | 3 | blast, 5 frames each. It loops, so end it: `AFTER(15) -> DIE` |
| `spikes` | 32×32 | 1 | hazard, hitbox 0.5. Works as a tile too |
| `spring` | 32×16 | 1 | bounce pad on the cell floor |
| `platform` | 62×12 | 1 | about two tiles wide, for riding (`STAND_ON`). `BLOCKED` checks from the cell holding an entity's center, so anything 64 px or wider misses walls on its left |
| `coin` | 16×16 | 4 | spinning pickup |
| `heart` | 18×16 | 1 | health pickup |
| `key` | 22×12 | 1 | opens a `door` |
| `dot` / `pellet` | 6 / 14 | 1 / 2 | maze pickups |
| `flag` | 24×32 | 2 ↔ | checkpoint or goal |
| `ground` | tile | 1 + top | dirt, with grass on top |
| `brick` | tile | 1 | breakable-looking block |
| `wall` | tile | 1 | blue maze / arena wall |
| `water` | tile | 1 | see-through. Use `solid=0` |
| `lava` | tile | 1 + top | hazard. Usually `solid=0` |
| `ladder` | tile | 1 | see-through rails. Use `solid=0` |
| `door` | tile | 1 | locked door with a keyhole |
| `goal` | tile | 1 | target marker (crates). Use `solid=0` |
| `crate` / `crate_done` | 30×30 | 1 | push block, normal / on a goal |
| `none` | 2×2 | 1 | invisible: spawners, markers |

---

## 4. Rules

```
TRIGGER & TRIGGER & ... -> EFFECT, EFFECT, ...
```

- All triggers must be true in the same frame. `!TRIGGER` negates one.
- Effects run in order.
- Rules run top to bottom, once a frame, before anything moves. Order matters:
  for example, `SET(_xvel, 0)` has to come before the walk rules that add to it.
- After an entity dies or `BECOME`s another type, the rest of its rules are skipped that frame.
- An entity with no rules does nothing: no gravity, and it can't hurt or be hurt.

### Entity variables

Lowercase names stand for other entities. A *binding* trigger fills one in:
`COLLIDE`, `NEAR`, `NEAREST`, `OWNER`, `AT`. The rule then runs once for each
match that passes the rest of the triggers.

- `e(TRIGGER)` checks a trigger on `e` instead of on `self`. `e(EFFECT)` applies an effect to `e`.
- `self` always means the entity running the rule.
- A variable must be filled in, from left to right, before it is used.
  Binding one that is already filled in acts as a filter.
- `FACING` inside `e(...)` still means **self's** facing.
- All matches are found before any effects run. So `READY(x)` can't stop two
  hits that happen in the same frame.

```
COLLIDE(e) & IS(e, player) & e(FALLING) -> DIE, e(SET(_yvel, 8))     # stomp
```

### Vars (numbers on an entity)

- Your own vars: any lowercase name that doesn't start with `_` (`hp`, `ammo`,
  `keys`). They start at 0.
- Built-in vars:

| Var | Meaning |
|---|---|
| `_xvel` `_yvel` | velocity in px per frame. **Y is up-positive:** jump = `SET(_yvel, 10)`, gravity = `ADD(_yvel, -0.6)` |
| `_xpos` `_ypos` | left edge, and bottom edge measured up from the bottom of the level, in px |
| `_facing` | 1 = right, -1 = left |
| `_age` | frames since spawn (read-only) |
| `_col` `_row` | grid cell holding the bottom-center. Row 0 is the bottom line of the map. Setting one moves the entity to that cell. |

`RANDOM(min, max)` can stand in for any plain number. It rolls a new value each time.

---

## 5. Triggers

| Trigger | True when |
|---|---|
| `AUTO` / `AUTO(n)` | every frame / every n frames (counted from spawn) |
| `START` | the entity's first frame (also after `BECOME`) |
| `AFTER(n)` | n or more frames since spawn |
| `BUTTON_PRESS(b)` | b was pressed (stays true a few frames until a rule uses it: see BUFFER) |
| `BUTTON_HELD(b)` | b is down |
| `BUTTON_RELEASE(b)` | b went up this frame |
| `ON_GROUND` | standing on something (includes coyote time) |
| `RISING` / `FALLING` | moving up / down |
| `LEDGE_AHEAD` | on the ground, with no floor just ahead |
| `FELL_OUT` | below the bottom of the level |
| `READY(timer)` | the timer from `COOLDOWN` has run out (or was never set) |
| `CHECK(v > n)` | var comparison: `<` `<=` `>` `>=` `==` `!=` |
| `COUNT(type == n)` | how many entities or tiles of that type exist |
| `STEPPING` | in the middle of a `STEP` glide |
| `BLOCKED(dir)` | the next grid cell that way is solid and we're up against it. `BLOCKED(FACING) -> TURN` turns around at walls. |
| `COLLIDE(e)` | **binds** e = each entity (hitboxes overlap) or tile (within 1 px) touching us |
| `NEAR(e, d)` | **binds** e = each entity within d px (center to center) |
| `NEAREST(e, type)` | **binds** e = the closest entity of that type |
| `OWNER(o)` | **binds** o = whoever spawned us |
| `AT(dir, e)` | **binds** e = each tile or entity in the next grid cell (`HERE` = our own cell) |
| `IS(e, type)` | e is that type. `IS(e, _tile)` is true for every tile. |
| `FROM(e, dir)` | e came at us from that side last frame. `FROM(e, UP)` means e landed on us. |

Directions: `UP` `DOWN` `LEFT` `RIGHT`, `FACING` (self's), and `RANDOM_DIR`.

## 6. Effects

| Effect | Does |
|---|---|
| `SET(v, n)` `ADD(v, n)` `SCALE(v, f)` `CLAMP(v, lo, hi)` | change a var |
| `WALK(speed)` | x velocity = speed in the facing direction |
| `MOVE_TOWARD(e, speed)` | velocity straight at e, in any direction |
| `SPRING_Y(k)` | accelerate back toward spawn height (bobbing) |
| `FACE(dir)` | set facing (`LEFT` `RIGHT` `UP` `DOWN` `-1` `1`). UP and DOWN keep the sprite's side. |
| `FACE_TOWARD(e)` | face left or right toward e |
| `TURN` | reverse facing |
| `STEP(dir)` / `STEP(dir, n)` | move one grid cell unless it's solid. With n, glide there over n frames. |
| `PATH_STEP(e)` / `PATH_STEP(e, n)` | STEP along the shortest grid path to e |
| `STAND_ON(e)` | stand on top of e like floor, and ride along with it |
| `SPAWN(type)` / `SPAWN(type, owner)` | a new entity just in front of us, facing our way |
| `BECOME(type)` | turn into another type: new rules, sprite and options. Keeps position, vars and timers. Age restarts. |
| `COOLDOWN(timer, frames)` | start a countdown for `READY(timer)` |
| `DIE` | remove this entity. On the player, it restarts the level. `t(DIE)` on a tile removes the tile. |
| `WIN` | the world is cleared: play stops and a banner shows |

The player can't be spawned and can't `BECOME` another type. Tiles can't be spawned or become types.

"""Shuffle: write a world's RULES.txt from random triggers and effects.

    python shuffle.py                  roll until a playable set turns up, write it
    python shuffle.py --seed 1234      rebuild that exact roll (seeds are printed)
    python shuffle.py --raw            skip the playtest: anything that parses
    python shuffle.py --play           write it, then start the game in that world
    python shuffle.py -w other_world   shuffle a different world (default: shuffle)

Rules are built from the vocabulary in rules.py (TRIGGERS / EFFECTS), using each
parameter's annotation ("bind", "ref", "var", "dir4" ...) to pick arguments
that make sense, so new triggers and effects join the shuffle automatically.
Entity types come from the world's level.txt, plus two invented types for
SPAWN and BECOME to use. Every type but the player gets a random sprite.

Unless --raw, each roll is played headless first and thrown away if:
  - it doesn't load,
  - the player dies or the world is won within 3 seconds of doing nothing,
  - pressing buttons doesn't move the player at least 2 tiles,
  - entities multiply past MAX_ENTITIES, or the engine raises an error.
That keeps the obviously broken rolls out; whether a roll is fun is up to you.

The first time it overwrites a hand-written RULES.txt, that file is kept as
RULES.handmade.txt next to it. While the game runs, run this again and press R.
"""
import argparse
import inspect
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

import engine  # noqa: E402
import rules  # noqa: E402

MARKER = "# SHUFFLED"           # first line of a generated file
BINDS = {"left": "LEFT A", "right": "RIGHT D", "jump": "SPACE W UP Z K", "act": "X J"}
INVENTED = ["mote", "zap"]      # extra entity types, so SPAWN / BECOME have something new
OWN_VARS = ["hp", "n"]
TIMERS = ["tick", "cool"]
ENT_VARS = ["e", "f"]           # entity variable names, bound by COLLIDE, NEAR ...
MAX_ENTITIES = 300
RULES_PER_TYPE = {"player": (6, 10)}    # (min, max) rules; others use DEFAULT_RULES
DEFAULT_RULES = (3, 6)

# How often each trigger / effect is picked (default 1). Uniform is mostly noise:
# these lean toward things that do something visible.
TRIGGER_WEIGHT = {"AUTO": 4, "COLLIDE": 3, "BUTTON_HELD": 3, "BUTTON_PRESS": 3, "ON_GROUND": 2,
                  "START": 0.5, "FELL_OUT": 0.5}
EFFECT_WEIGHT = {"ADD": 4, "SET": 3, "WALK": 2, "TURN": 1.5, "SPAWN": 1.5, "WIN": 0.2}
PLAYER_TRIGGER_WEIGHT = {"BUTTON_HELD": 6, "BUTTON_PRESS": 5, "BUTTON_RELEASE": 1}
NOT_FOR_OTHERS = {"BUTTON_HELD", "BUTTON_PRESS", "BUTTON_RELEASE"}   # enemies ignoring input reads better

# Ranges for numbers, by var: (SET range, ADD range)
VAR_RANGE = {
    "_xvel": ((-8, 8), (-4, 4)),
    "_yvel": ((-12, 12), (-1.2, 1.2)),
    "_facing": ((-1, 1), (-2, 2)),
    "_xpos": ((0, 3000), (-64, 64)),
    "_ypos": ((0, 400), (-64, 64)),
    "_col": ((1, 90), (-2, 2)),
    "_row": ((1, 12), (-2, 2)),
    "_age": ((0, 600), (0, 0)),
}
WRITE_VARS = ["_xvel"] * 4 + ["_yvel"] * 4 + ["_facing", "_xpos", "_ypos", "_col", "_row"] + OWN_VARS * 2
READ_VARS = WRITE_VARS + ["_age"]


def fmt(x):
    """3 significant digits (0.0023 stays 0.0023), but whole numbers from 100 up."""
    return str(round(x)) if abs(x) >= 100 else f"{x:.3g}"


def var_range(var, adding=False):
    r = VAR_RANGE.get(var, ((0, 5), (-1, 1)))
    return r[1] if adding else r[0]


class Roller:
    """One shuffle: all randomness comes from self.r, seeded."""

    def __init__(self, seed, types, sprites):
        self.r = random.Random(seed)
        self.seed = seed
        self.types = types              # entity types, player first
        self.sprites = sorted(s for s in sprites if s not in ("player", "none"))

    # --- numbers
    def num(self, lo, hi, whole=False, allow_random=True):
        if whole:
            return str(self.r.randint(int(lo), int(hi)))
        if allow_random and self.r.random() < 0.1 and hi > lo:     # sometimes a fresh roll every use
            a, b = sorted(self.r.uniform(lo, hi) for _ in range(2))
            return f"RANDOM({fmt(a)}, {fmt(b)})"
        return fmt(self.r.uniform(lo, hi))

    # --- one argument, from the parameter's annotation (kind) and name
    def arg(self, call, pname, kind, bound, args_so_far):
        r = self.r
        others = [v for v in bound if v != "self"]
        if kind == "bind":
            free = [v for v in ENT_VARS if v not in bound]
            return r.choice(free) if free else r.choice(ENT_VARS)
        if kind == "ref":
            return r.choice(others)
        if kind == "type":
            return r.choice(self.types + ["_tile"])
        if kind == "spawn":
            return r.choice([t for t in self.types if t != "player"])
        if kind == "button":
            return r.choice(list(BINDS))
        if kind == "dir":
            return r.choice(["LEFT", "RIGHT", "LEFT", "RIGHT", "UP", "DOWN"])
        if kind == "dir4":
            return r.choice(list(rules.DIRS4) + ["FACING", "RANDOM_DIR"])
        if kind == "cell":
            return r.choice(list(rules.CELL_DIRS) + ["FACING"])
        if kind == "count":
            return "1" if r.random() < 0.5 else str(r.randint(2, 120))
        if kind == "var":
            return r.choice(WRITE_VARS)
        if kind == "compare":
            var = r.choice(READ_VARS)
            lo, hi = var_range(var)
            return f"{var} {r.choice(list(rules.COMPARE_OPS))} {round(r.uniform(lo, hi), 1):g}"
        if kind == "count_compare":
            return f"{r.choice(self.types)} {r.choice(list(rules.COMPARE_OPS))} {r.randint(0, 5)}"
        # plain arguments: go by the parameter's name
        if pname == "timer":
            return r.choice(TIMERS)
        if pname == "frames":
            if call in ("STEP", "PATH_STEP"):
                return str(r.randint(4, 16))
            return self.num(5, 300, whole=True)
        if pname == "dist":
            return self.num(20, 200)
        if pname == "speed":
            return self.num(-5, 5) if call == "WALK" else self.num(0.5, 5)
        if pname == "k":
            return self.num(0.0005, 0.01)
        if pname == "f":
            return self.num(0.3, 1.3)
        if pname in ("n", "lo", "hi"):
            var = args_so_far[0]
            lo, hi = var_range(var, adding=(call == "ADD"))
            if var == "_facing" and call == "SET":
                return r.choice(["-1", "1"])
            return self.num(lo, hi, whole=var in ("_col", "_row"), allow_random=call != "CLAMP")
        return self.num(-10, 10)

    # --- one trigger or effect
    def call(self, registry, weights, bound, as_trigger):
        r = self.r
        others = [v for v in bound if v != "self"]
        names = list(registry)
        for _ in range(50):
            name = r.choices(names, [weights.get(n, 1) for n in names])[0]
            spec = registry[name]
            if "ref" in spec.kinds and not others:
                continue
            params = list(inspect.signature(spec.fn).parameters.values())[2:]
            required = [p for p in params if p.default is inspect.Parameter.empty]
            use = params if len(params) > len(required) and r.random() < 0.4 else required
            if name == "SPAWN":
                use = required          # an owner arg would hand the spawn to someone else: rarely useful
            args = []
            new_bound = set(bound)
            for p in use:
                kind = spec.kinds[params.index(p)]
                a = self.arg(name, p.name, kind, new_bound, args)
                if kind == "bind":
                    new_bound.add(a)
                args.append(a)
            if name == "CLAMP":                      # keep lo <= hi
                args[1:] = sorted(args[1:], key=float)
            text = f"{name}({', '.join(args)})" if args else name
            binds_new = spec.binds is not None and args[spec.binds] not in bound
            # someone else does it: e(FALLING), e(SET(_yvel, 8))
            if others and spec.binds is None and r.random() < 0.3:
                text = f"{r.choice(others)}({text})"
            if as_trigger and not binds_new and name != "AUTO" and r.random() < 0.2:   # !AUTO never fires
                text = "!" + text
            bound.update(new_bound)
            return name, text
        raise RuntimeError("no trigger/effect fits")       # can't happen: AUTO / SET need nothing

    def rule(self, kind):
        r = self.r
        bound = {"self"}
        tw = dict(TRIGGER_WEIGHT)
        if kind == "player":
            tw.update(PLAYER_TRIGGER_WEIGHT)
        else:
            tw.update({n: 0 for n in NOT_FOR_OTHERS})
        ew = dict(EFFECT_WEIGHT)
        if kind == "player":
            ew["BECOME"] = 0                        # the player can't change type anyway
        trigs = []
        for _ in range(r.choice([1, 1, 2, 2, 3])):
            name, text = self.call(rules.TRIGGERS, tw, bound, True)
            if (name == "AUTO" and trigs) or text in trigs:    # AUTO only makes sense alone; no repeats
                continue
            trigs.append(text)
        effs = [self.call(rules.EFFECTS, ew, bound, False)[1] for _ in range(r.choice([1, 1, 2, 3]))]
        return f"{' & '.join(trigs)} -> {', '.join(effs)}"

    def section(self, kind):
        lo, hi = RULES_PER_TYPE.get(kind, DEFAULT_RULES)
        body = [self.rule(kind) for _ in range(self.r.randint(lo, hi))]
        if kind == "player":
            header = "[player]"
            own = [v for v in OWN_VARS if any(v in line for line in body)]
            if own:
                header = f"[player: hud={' '.join(own)}]"
        else:
            header = f"[{kind}: sprite={self.r.choice(self.sprites)}]"
        return [header] + body

    def text(self):
        lines = [MARKER + f" seed={self.seed}",
                 f"# Made by shuffle.py. Rebuild: python shuffle.py --seed {self.seed}",
                 "# Every rule below is random. Edit freely, but shuffling again overwrites it.", ""]
        lines += [f"BIND {b}: {keys}" for b, keys in BINDS.items()]
        for kind in self.types:
            lines += [""] + self.section(kind)
        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- playtest
class FakeKeys:
    """Stands in for pygame.key.get_pressed() in the headless playtest."""

    def __init__(self):
        self.down = set()

    def __getitem__(self, k):
        return k in self.down


def playtest(world_dir, rules_text, seed):
    """Run the roll headless. Returns None if it passes, else why not."""
    with tempfile.TemporaryDirectory() as tmp:
        wdir = Path(tmp) / "candidate"
        wdir.mkdir()
        shutil.copy(world_dir / "level.txt", wdir / "level.txt")
        (wdir / "RULES.txt").write_text(rules_text, encoding="utf-8")
        engine.WORLDS_DIR = Path(tmp)
        keys = FakeKeys()
        real_get_pressed = pygame.key.get_pressed
        pygame.key.get_pressed = lambda: keys
        random.seed(seed)                    # RANDOM(...) and RANDOM_DIR in the rules
        try:
            try:
                game = engine.Game("candidate")
            except (engine.LevelError, rules.RuleError) as err:
                return f"doesn't load: {err}"
            # 1. hands off for 3 seconds
            for _ in range(180):
                game.update()
                if game.deaths:
                    return "player dies without input"
                if game.won:
                    return "wins without input"
                if len(game.others) > MAX_ENTITIES:
                    return "too many entities"
            # 2. mash buttons for 10 seconds
            codes = {b: sorted(game.input.keys_for(b))[0] for b in BINDS}
            start = game.player.rect.center
            moved = 0
            rr = random.Random(seed)
            for frame in range(600):
                if frame % 20 == 0:
                    for b, code in codes.items():
                        want = rr.random() < (0.5 if b in ("left", "right") else 0.3)
                        if want and code not in keys.down:
                            keys.down.add(code)
                            game.input.press(code)
                        elif not want and code in keys.down:
                            keys.down.discard(code)
                            game.input.release(code)
                deaths = game.deaths
                game.update()
                if game.deaths > deaths:
                    start = game.player.rect.center
                if game.won:
                    break
                p = game.player.rect.center
                moved = max(moved, abs(p[0] - start[0]), abs(p[1] - start[1]))
                if len(game.others) > MAX_ENTITIES:
                    return "too many entities"
            if moved < 2 * engine.TILE:
                return "buttons don't move the player"
        except Exception as err:             # a runtime crash in the engine is a failed roll too
            return f"crashed: {type(err).__name__}: {err}"
        finally:
            pygame.key.get_pressed = real_get_pressed
            engine.WORLDS_DIR = engine.BASE_DIR / "worlds"
    return None


def loads(rules_text, types):
    """For --raw: None if the rules parse, else why not."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "RULES.txt"
        path.write_text(rules_text, encoding="utf-8")
        try:
            rules.load_rules(path, set(engine.ENGINE_TYPES) | set(types), set(engine.SPRITES))
        except rules.RuleError as err:
            return f"doesn't load: {err}"
    return None


def world_types(world_dir):
    rows, legend = engine.load_level(world_dir / "level.txt")
    used = {legend[ch] for row in rows for ch in row if ch in legend}
    found = sorted(t for t in used if t != "player")
    return ["player"] + found + [t for t in INVENTED if t not in found]


def main():
    ap = argparse.ArgumentParser(description="Write a world's RULES.txt from random rules.")
    ap.add_argument("-w", "--world", default="shuffle", help="world folder in worlds/ (default: shuffle)")
    ap.add_argument("--seed", type=int, help="rebuild this roll instead of rolling new ones")
    ap.add_argument("--raw", action="store_true", help="skip the playtest: write anything that loads")
    ap.add_argument("--tries", type=int, default=300, help="rolls to try before giving up (default 300)")
    ap.add_argument("--play", action="store_true", help="start the game in this world afterwards")
    args = ap.parse_args()

    world_dir = engine.WORLDS_DIR / args.world
    if not (world_dir / "level.txt").is_file():
        sys.exit(f"no level.txt in {world_dir}")

    if not args.play:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")    # no window for the playtest
    pygame.init()
    pygame.display.set_mode((engine.SCREEN_W, engine.SCREEN_H) if args.play else (1, 1))
    engine.SPRITES.update(engine.build_sprites())
    types = world_types(world_dir)

    seeds = [args.seed] if args.seed is not None else [random.randrange(1_000_000) for _ in range(args.tries)]
    fails = {}
    for seed in seeds:
        text = Roller(seed, types, engine.SPRITES).text()
        why = loads(text, types) if args.raw else playtest(world_dir, text, seed)
        if why is None:
            break
        reason = why.split(":")[0]
        fails[reason] = fails.get(reason, 0) + 1
        if args.seed is not None:
            print(f"seed {seed} fails the playtest: {why}")
            print("Writing it anyway, since you asked for that seed.")
            break
    else:
        summary = ", ".join(f"{n} {why}" for why, n in sorted(fails.items(), key=lambda x: -x[1]))
        sys.exit(f"no playable roll in {len(seeds)} tries ({summary}). Try again or use --raw.")

    target = world_dir / "RULES.txt"
    if target.is_file() and not target.read_text(encoding="utf-8").startswith(MARKER):
        keep = world_dir / "RULES.handmade.txt"
        if not keep.exists():
            shutil.copy(target, keep)
            print(f"kept your hand-written rules as {keep.relative_to(engine.BASE_DIR)}")
    target.write_text(text, encoding="utf-8")
    tried = sum(fails.values()) + 1
    print(f"seed {seed}: wrote {target.relative_to(engine.BASE_DIR)}"
          + (f" (roll {tried}; rejected: {', '.join(f'{n} {w}' for w, n in fails.items())})" if fails else ""))
    print(text)

    if args.play:
        pygame.quit()
        sys.argv = [sys.argv[0], "-w", args.world]
        engine.main()


if __name__ == "__main__":
    main()

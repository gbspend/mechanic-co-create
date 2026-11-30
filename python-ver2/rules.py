"""Rule grammar: parsing RULES.txt and the trigger/effect vocabulary.

A section header names an entity type and can set options:
    [walker]                          rules for entities of type walker
    [chaser: sprite=walker, hitbox=0.6]   art from the sprite library, hitbox size
    [brick: tile, sprite=brick]       a tile type (placed by level LEGEND letters; no rules)
    [water: tile, solid=0]            a tile you can pass through (still seen by COLLIDE)

A rule is   TRIGGER [& TRIGGER ...] -> EFFECT [, EFFECT ...]
  - All triggers must be true (in the same frame) for the effects to run.
  - Prefix a trigger with ! to negate it.
  - Rules run top to bottom, once per frame, before physics moves the entity.

Entity variables (lowercase names) stand for other entities:
  - A binding trigger such as COLLIDE(e) fills in e, once for every entity it
    finds. Later triggers in the rule filter those matches, and the effects
    run once per surviving match.
  - v(TRIGGER) / v(EFFECT) asks or applies something on entity v instead of self:
        COLLIDE(e) & IS(e, player) & e(FALLING) -> DIE, e(SET(_yvel, 8))
  - `self` is always bound to the entity running the rule.
  - A variable must be bound (left to right) before it is used. Binding a
    variable that is already bound filters instead: COLLIDE(e) then means
    "touching e".

To add vocabulary, write a function below with @trigger("NAME") or
@effect("NAME"). It receives (ent, ctx, *args) where args come from the rule
text (numbers become floats, anything else stays a string). Annotate a
parameter to give it a meaning that is checked on load:
    "bind"    a variable this trigger fills in; the function receives None
              there and returns the list of candidate entities
    "ref"     an already-bound variable; the function receives the entity
    "type"    an entity type: a [section] name, or an engine type like _tile
    "spawn"   an entity type that can be spawned (not an engine type like _tile)
    "button"  a BIND name or a key name
    "dir"     UP, DOWN, LEFT, RIGHT, -1 or 1
    "dir4"    UP, DOWN, LEFT, RIGHT, FACING (self's) or RANDOM_DIR (grid directions)
    "cell"    a dir4 or HERE (our own cell)
    "count_compare"  a type and a comparison such as dot == 0
    "count"   a whole number of frames, 1 or more (no RANDOM)
    "var"     a var name: built-in (_xvel ...) or rule-made (ammo ...)
    "compare" a comparison such as hp <= 0 (becomes a Compare)
Arity is checked too, so typos fail at startup with a line number.

Anywhere a plain number goes, RANDOM(min, max) can stand in. It rolls a new
value (any number in the range) every time its trigger or effect runs.

Vars are numbers on an entity. Names starting with _ are built-ins mapped to
engine state (BUILTIN_VARS); any other name is made by rules and starts at 0.

Y velocity in rules is UP-POSITIVE (jump = SET(_yvel, 10), gravity = ADD(_yvel, -0.6)),
even though pygame's screen y grows downward. The conversion happens here.
"""
import inspect
import random
import re
from dataclasses import dataclass, field

import pygame

TRIGGERS = {}
EFFECTS = {}
STOMP_TOLERANCE = 6       # px: how far past a hitbox edge a FROM still counts


class RuleError(Exception):
    pass


@dataclass
class Spec:
    fn: object
    kinds: list           # annotation ("bind", "ref", ...) or None, per rule-text parameter
    binds: int = None     # index of the "bind" parameter, if any


def _register(registry, name):
    def deco(fn):
        params = list(inspect.signature(fn).parameters.values())[2:]
        kinds = [p.annotation if isinstance(p.annotation, str) else None for p in params]
        binds = kinds.index("bind") if "bind" in kinds else None
        registry[name] = Spec(fn, kinds, binds)
        return fn
    return deco


def trigger(name):
    return _register(TRIGGERS, name)


def effect(name):
    return _register(EFFECTS, name)


# ---------------------------------------------------------------- input
def key_code(name):
    try:
        return pygame.key.key_code(name.lower())
    except ValueError:
        return None


class Input:
    """Per-frame button state, with named buttons from BIND lines.

    Input buffering: a press keeps BUTTON_PRESS true for up to buffer_frames
    more frames, until a rule that tests it fires. Every rule that frame still
    sees it; it's used up at the end of the frame. So a rule that would react
    on the press frame still does, and a press nothing could use yet (jump
    just before landing) waits a moment for a rule that can.

    Presses are buffered per BIND name, so a key in two BINDs counts for both.
    BUFFER lines in RULES.txt (buffers: name -> (group, frames)) give names
    their own lifetime, and a press of one name in a group cancels the others'
    pending presses: BUFFER up down left right: 60 remembers only the newest
    direction, for up to a second. Raw key names (BUTTON_PRESS(SPACE)) use
    buffer_frames.
    """

    def __init__(self, bindings, buffer_frames=0, buffers=None):
        self.bindings = bindings          # name -> set of key codes
        self.buffer_frames = buffer_frames
        self.buffers = buffers or {}      # name -> (group id, frames), from BUFFER lines
        self.held = None
        self.pressed = {}                 # raw key -> buffered frames left
        self.pending = {}                 # BIND name -> buffered frames left
        self.released = set()
        self.used_keys = set()            # consumed by a firing rule this frame
        self.used_names = set()

    def press(self, key):
        self.pressed[key] = self.buffer_frames
        for name, keys in self.bindings.items():
            if key not in keys:
                continue
            group, frames = self.buffers.get(name, (None, self.buffer_frames))
            if group is not None:          # newest press in a group wins
                for other, (g, _) in self.buffers.items():
                    if g == group and other != name:
                        self.pending.pop(other, None)
            self.pending[name] = frames

    def release(self, key):
        self.released.add(key)

    def use(self, b):
        if b in self.bindings:
            if b in self.pending:
                self.used_names.add(b)
        else:
            self.used_keys |= self.keys_for(b) & self.pressed.keys()

    def end_frame(self):
        for live, used in ((self.pressed, self.used_keys), (self.pending, self.used_names)):
            for k in list(live):
                if k in used or live[k] <= 0:
                    del live[k]
                else:
                    live[k] -= 1
            used.clear()
        self.released.clear()

    def clear(self):
        self.pressed.clear()
        self.pending.clear()
        self.released.clear()
        self.used_keys.clear()
        self.used_names.clear()

    def keys_for(self, button):
        if button in self.bindings:
            return self.bindings[button]
        code = key_code(button)
        return {code} if code is not None else set()

    def is_held(self, b):
        return any(self.held[k] for k in self.keys_for(b))

    def was_pressed(self, b):
        if b in self.bindings:
            return b in self.pending
        return not self.keys_for(b).isdisjoint(self.pressed)

    def was_released(self, b):
        return not self.released.isdisjoint(self.keys_for(b))


# ---------------------------------------------------------------- triggers
@trigger("AUTO")
def t_auto(ent, ctx, frames: "count" = 1):
    """Every frame, or every n frames with AUTO(n) (counted from spawn)."""
    return ent.age % int(frames) == 0


@trigger("BUTTON_PRESS")
def t_button_press(ent, ctx, b: "button"):
    return ctx.input.was_pressed(b)


@trigger("BUTTON_HELD")
def t_button_held(ent, ctx, b: "button"):
    return ctx.input.is_held(b)


@trigger("BUTTON_RELEASE")
def t_button_release(ent, ctx, b: "button"):
    return ctx.input.was_released(b)


@trigger("ON_GROUND")
def t_on_ground(ent, ctx):
    return ent.on_ground


@trigger("RISING")
def t_rising(ent, ctx):
    return ent.vy < 0


@trigger("FALLING")
def t_falling(ent, ctx):
    return ent.vy > 0


@trigger("READY")
def t_ready(ent, ctx, timer):
    return ent.timers.get(timer, 0) <= 0


@trigger("START")
def t_start(ent, ctx):
    return ent.age == 0


def _ahead_x(ent):
    return ent.rect.right if ent.facing > 0 else ent.rect.left - 1


@trigger("LEDGE_AHEAD")
def t_ledge_ahead(ent, ctx):
    return ent.on_ground and not ctx.solid_at(_ahead_x(ent), ent.rect.bottom + 2)


@trigger("FELL_OUT")
def t_fell_out(ent, ctx):
    return ent.rect.top > ctx.level_h


@trigger("AFTER")
def t_after(ent, ctx, frames):
    return ent.age >= frames


# --- triggers about other entities
@trigger("COLLIDE")
def t_collide(ent, ctx, e: "bind"):
    return [o for o in ent.contacts if not o.dead]


@trigger("NEAR")
def t_near(ent, ctx, e: "bind", dist):
    ax, ay = ent.rect.center
    return [o for o in ctx.entities()
            if o is not ent and not o.dead
            and (o.rect.centerx - ax) ** 2 + (o.rect.centery - ay) ** 2 <= dist * dist]


@trigger("OWNER")
def t_owner(ent, ctx, o: "bind"):
    return [ent.owner] if ent.owner is not None else []


@trigger("IS")
def t_is(ent, ctx, e: "ref", kind: "type"):
    """e is of that type. IS(e, _tile) is true for every tile, whatever its type."""
    return e.kind == kind or (kind == "_tile" and getattr(e, "is_tile", False))


@trigger("FROM")
def t_from(ent, ctx, e: "ref", direction: "dir4"):
    """e came at us from that side: last frame, e's near edge was beyond our
    hitbox edge on that side. FROM(e, UP): e landed on us; DOWN: hit us from under."""
    hb, d = ent.hitbox, _pick(direction)
    if d == "UP":
        return e.prev_bottom <= hb.top + STOMP_TOLERANCE
    if d == "DOWN":
        return e.prev_top >= hb.bottom - STOMP_TOLERANCE
    if d == "LEFT":
        return e.prev_right <= hb.left + STOMP_TOLERANCE
    return e.prev_left >= hb.right - STOMP_TOLERANCE


# --- grid: tile-sized cells, usable alongside pixel movement
DIRS4 = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}   # (col, screen row) steps
CELL_DIRS = dict(DIRS4, HERE=(0, 0))
OPPOSITE = {"UP": "DOWN", "DOWN": "UP", "LEFT": "RIGHT", "RIGHT": "LEFT"}


def _pick(direction):
    """RANDOM_DIR rolls one of the four directions each time it's used."""
    return random.choice(list(DIRS4)) if direction == "RANDOM_DIR" else direction


def _neighbor(ent, ctx, direction):
    c, r = ctx.cell_of(ent)
    dc, dr = CELL_DIRS[direction]
    return c + dc, r + dr


@trigger("BLOCKED")
def t_blocked(ent, ctx, direction: "dir4"):
    """The next grid cell that way holds a solid tile or a solid entity, and we're
    up against it: lined up in our own cell, or (pixel movers) about touching it.
    BLOCKED(FACING) is the wall-ahead check."""
    direction = _pick(direction)
    c, r = _neighbor(ent, ctx, direction)
    return ctx.cell_solid(c, r) and ctx.front_gap(ent, direction, c, r) <= 1


@trigger("AT")
def t_at(ent, ctx, direction: "cell", e: "bind"):
    """e = each tile or entity in the next cell that way (HERE: our own cell).
    A gliding entity counts as being in the cell it's stepping into."""
    c, r = _neighbor(ent, ctx, _pick(direction))
    return [o for o in ctx.occupants(c, r) if o is not ent]


@trigger("NEAREST")
def t_nearest(ent, ctx, e: "bind", kind: "type"):
    """e = the closest entity of that type (center to center), if there is one."""
    ax, ay = ent.rect.center
    best = [o for o in ctx.entities() if o is not ent and not o.dead and o.kind == kind]
    if not best:
        return []
    return [min(best, key=lambda o: (o.rect.centerx - ax) ** 2 + (o.rect.centery - ay) ** 2)]


@trigger("COUNT")
def t_count(ent, ctx, cmp: "count_compare"):
    """How many live entities or tiles of a type exist, e.g. COUNT(dot == 0)."""
    value = cmp.value.roll() if isinstance(cmp.value, Random) else cmp.value
    return COMPARE_OPS[cmp.op](ctx.count(cmp.var), value)


@trigger("STEPPING")
def t_stepping(ent, ctx):
    """In the middle of a STEP glide."""
    return ent.step is not None


# ---------------------------------------------------------------- effects
# --- vars: numbers stored on an entity
# Built-in vars start with "_" and map onto engine state. Everything else is a
# rule-made var: it springs into existence (at 0) the first time it's read or
# written, so ADD(ammo, 1) on an entity with no ammo yet leaves it at 1.
def _set_xpos(ent, ctx, v):
    ent.fx = float(v)
    ent.rect.x = round(ent.fx)


def _set_ypos(ent, ctx, v):
    ent.fy = float(ctx.level_h - v - ent.rect.h)
    ent.rect.y = round(ent.fy)


def _set_facing(ent, ctx, v):
    ent.facing = 1 if v >= 0 else -1
    ent.face_dir = "RIGHT" if v >= 0 else "LEFT"


def _get_col(ent, ctx):
    return ctx.cell_of(ent)[0]


def _get_row(ent, ctx):
    return ctx.rows - 1 - ctx.cell_of(ent)[1]


def _set_cell(ent, ctx, col, row):
    ent.step = None
    _place(ent, *ctx.cell_topleft(ent, int(col), ctx.rows - 1 - int(row)))


BUILTIN_VARS = {
    # name: (getter, setter or None for read-only)
    "_xvel":   (lambda e, c: e.vx, lambda e, c, v: setattr(e, "vx", v)),
    "_yvel":   (lambda e, c: -e.vy, lambda e, c, v: setattr(e, "vy", -v)),      # up-positive
    "_xpos":   (lambda e, c: e.fx, _set_xpos),                                   # left edge, px
    "_ypos":   (lambda e, c: c.level_h - (e.fy + e.rect.h), _set_ypos),          # bottom edge, px above level bottom
    "_facing": (lambda e, c: e.facing, _set_facing),                             # 1 right, -1 left
    "_age":    (lambda e, c: e.age, None),                                       # frames since spawn
    # grid cell holding the entity's bottom-center; row 0 = bottom line of level.txt
    "_col":    (_get_col, lambda e, c, v: _set_cell(e, c, v, _get_row(e, c))),
    "_row":    (_get_row, lambda e, c, v: _set_cell(e, c, _get_col(e, c), v)),
}
# Tiles (static) can read built-ins, but writing them does nothing.


def get_var(ent, ctx, name):
    if name in BUILTIN_VARS:
        return BUILTIN_VARS[name][0](ent, ctx)
    return ent.vars.setdefault(name, 0.0)


def set_var(ent, ctx, name, value):
    if name in BUILTIN_VARS:
        if not getattr(ent, "static", False):
            BUILTIN_VARS[name][1](ent, ctx, value)
    else:
        ent.vars[name] = value


@effect("SET")
def e_set(ent, ctx, var: "var", n):
    set_var(ent, ctx, var, n)


@effect("ADD")
def e_add(ent, ctx, var: "var", n):
    set_var(ent, ctx, var, get_var(ent, ctx, var) + n)


@effect("SCALE")
def e_scale(ent, ctx, var: "var", f):
    set_var(ent, ctx, var, get_var(ent, ctx, var) * f)


@effect("CLAMP")
def e_clamp(ent, ctx, var: "var", lo, hi):
    set_var(ent, ctx, var, max(lo, min(hi, get_var(ent, ctx, var))))


COMPARE_OPS = {
    "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
    "==": lambda a, b: a == b, "!=": lambda a, b: a != b,
}


@trigger("CHECK")
def t_check(ent, ctx, cmp: "compare"):
    value = cmp.value.roll() if isinstance(cmp.value, Random) else cmp.value
    return COMPARE_OPS[cmp.op](get_var(ent, ctx, cmp.var), value)


@effect("FACE")
def e_face(ent, ctx, direction: "dir"):
    """Face a direction. UP / DOWN only change FACING; the sprite keeps its side."""
    _face(ent, {-1: "LEFT", 1: "RIGHT"}.get(direction, direction))


def _face(ent, direction):
    ent.face_dir = direction
    if direction in ("LEFT", "RIGHT"):
        ent.facing = DIRS4[direction][0]


@effect("FACE_TOWARD")
def e_face_toward(ent, ctx, e: "ref"):
    _face(ent, "RIGHT" if e.rect.centerx >= ent.rect.centerx else "LEFT")


@effect("TURN")
def e_turn(ent, ctx):
    _face(ent, OPPOSITE[ent.face_dir])


@effect("STAND_ON")
def e_stand_on(ent, ctx, e: "ref"):
    """Stand on top of e, as if it were floor.

    Sits 1px into e's hitbox so the two stay in contact next frame, counts as
    on_ground after this frame's move, and rides along with e's velocity.
    """
    ent.rect.bottom = e.hitbox.top + 1
    ent.fy = float(ent.rect.y)
    ent.vy = max(e.vy, 0)
    ent.vx += e.vx
    ent.supported = True


@effect("STEP")
def e_step(ent, ctx, direction: "dir4", frames=0):
    """Move one grid cell, if that cell isn't solid. Lines up with the current
    cell first. frames > 0 glides there over that many frames (velocity is
    ignored meanwhile); 0 jumps there at once. Also faces that way."""
    if getattr(ent, "static", False) or ent.step is not None:
        return
    direction = _pick(direction)
    c, r = ctx.cell_of(ent)
    tc, tr = _neighbor(ent, ctx, direction)
    _face(ent, direction)
    if ctx.cell_solid(tc, tr):
        return
    ent.vx = ent.vy = 0.0
    sx, sy = ctx.cell_topleft(ent, c, r)
    tx, ty = ctx.cell_topleft(ent, tc, tr)
    if frames <= 0:
        _place(ent, tx, ty)
    else:
        _place(ent, sx, sy)
        ent.step = [sx, sy, tx, ty, int(frames), 0]
        ent.step_cell = (tc, tr)


def _place(ent, x, y):
    ent.fx, ent.fy = float(x), float(y)
    ent.rect.topleft = (round(x), round(y))


@effect("PATH_STEP")
def e_path_step(ent, ctx, e: "ref", frames=0):
    """STEP one cell along a shortest grid path to e (around solid cells)."""
    direction = ctx.path_dir(ent, e)
    if direction is not None:
        e_step(ent, ctx, direction, frames)


@effect("MOVE_TOWARD")
def e_move_toward(ent, ctx, e: "ref", speed):
    """Set velocity to speed px/frame straight at e's center (any direction)."""
    dx = e.rect.centerx - ent.rect.centerx
    dy = e.rect.centery - ent.rect.centery
    dist = (dx * dx + dy * dy) ** 0.5
    if dist > 0:
        ent.vx, ent.vy = dx / dist * speed, dy / dist * speed


@effect("BECOME")
def e_become(ent, ctx, kind: "spawn"):
    """Turn into another type: its rules, sprite and options from next frame,
    keeping position, vars and timers. Its age restarts, so START, AUTO(n) and
    AFTER count from the change. The player can't change type."""
    ctx.become(ent, kind)


@effect("WIN")
def e_win(ent, ctx):
    """The world is cleared: play stops and a banner shows."""
    ctx.win()


@effect("WALK")
def e_walk(ent, ctx, speed):
    ent.vx = ent.facing * speed


@effect("SPRING_Y")
def e_spring_y(ent, ctx, k):
    ent.vy -= k * (ent.fy - ent.home[1])


@effect("DIE")
def e_die(ent, ctx):
    ent.dead = True


@effect("SPAWN")
def e_spawn(ent, ctx, kind: "spawn", owner: "ref" = None):
    """New entity of `kind` just in front of ent, same facing. owner defaults to ent."""
    ctx.spawn(kind, ent, owner if owner is not None else ent)


@effect("COOLDOWN")
def e_cooldown(ent, ctx, timer, frames):
    ent.timers[timer] = frames


# ---------------------------------------------------------------- rules
@dataclass
class Var:
    name: str


@dataclass
class Compare:
    var: str
    op: str
    value: object             # float or Random


@dataclass
class Random:
    lo: float
    hi: float

    def roll(self):
        return random.uniform(self.lo, self.hi)


@dataclass
class Call:
    name: str
    spec: Spec
    args: tuple
    negate: bool = False
    target: str = None        # variable name for v(...), else None = self

    def resolve(self, env):
        """Args for the function: variables become entities; the bind slot is None."""
        out = []
        for i, a in enumerate(self.args):
            if i == self.spec.binds:
                out.append(None)
            elif isinstance(a, Var):
                out.append(env[a.name])
            elif isinstance(a, Random):
                out.append(a.roll())
            elif a == "FACING":                  # always self's facing, even inside e(...)
                out.append(env["self"].face_dir)
            else:
                out.append(a)
        return out

    def apply(self, env, ctx):
        self.spec.fn(env[self.target or "self"], ctx, *self.resolve(env))


@dataclass
class Rule:
    triggers: list
    effects: list
    text: str
    line: int

    def matches(self, ent, ctx):
        """Every variable binding that satisfies all triggers."""
        out = []

        def solve(i, env):
            if i == len(self.triggers):
                out.append(dict(env))
                return
            t = self.triggers[i]
            subject = env[t.target or "self"]
            result = t.spec.fn(subject, ctx, *t.resolve(env))
            if t.spec.binds is None:
                if bool(result) != t.negate:
                    solve(i + 1, env)
                return
            var = t.args[t.spec.binds].name
            if var in env:                       # already bound: acts as a filter
                if (env[var] in result) != t.negate:
                    solve(i + 1, env)
            else:
                for cand in result:
                    env[var] = cand
                    solve(i + 1, env)
                env.pop(var, None)

        solve(0, {"self": ent})
        return out

    def run(self, ent, ctx):
        envs = self.matches(ent, ctx)
        if envs:                                  # fired: consume buffered presses it used
            for t in self.triggers:
                if t.name == "BUTTON_PRESS" and not t.negate:
                    ctx.input.use(t.args[0])
        for env in envs:
            if ent.dead:
                break
            for e in self.effects:
                e.apply(env, ctx)


@dataclass
class RuleSet:
    bindings: dict = field(default_factory=dict)
    buffers: dict = field(default_factory=dict)    # BIND name -> (group id, frames), from BUFFER lines
    coyote: dict = field(default_factory=dict)     # entity type -> coyote frames, from COYOTE lines
    sections: dict = field(default_factory=dict)   # section name (entity type) -> [Rule]
    options: dict = field(default_factory=dict)    # section name -> {"sprite", "hitbox", "tile", "solid"}

    def is_tile(self, kind):
        return bool(self.options.get(kind, {}).get("tile"))

    def run(self, section, ent, ctx):
        for rule in self.sections.get(section, ()):
            if ent.dead or ent.kind != section:   # after DIE or BECOME, skip the rest
                break
            rule.run(ent, ctx)


# ---------------------------------------------------------------- parsing
CALL_RE = re.compile(r"^(!?)\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:\((.*)\))?$")
VAR_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


def split_top(s, sep):
    """Split on sep, ignoring separators inside parentheses."""
    parts, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return [p.strip() for p in parts]


RANDOM_RE = re.compile(r"^RANDOM\s*\((.*)\)$")
COMPARE_RE = re.compile(r"^([a-z_][a-z0-9_]*)\s*(<=|>=|==|!=|<|>)\s*(.+)$")


def parse_arg(a):
    m = RANDOM_RE.match(a)
    if m:
        parts = split_top(m.group(1), ",")
        try:
            lo, hi = (float(p) for p in parts)
        except ValueError:
            raise RuleError(f"RANDOM needs two numbers, like RANDOM(2, 5), got {a!r}")
        if lo > hi:
            raise RuleError(f"RANDOM(min, max) has min > max in {a!r}")
        return Random(lo, hi)
    try:
        return float(a)
    except ValueError:
        return a


class Parser:
    def __init__(self, lineno, checks):
        self.lineno = lineno
        self.checks = checks      # deferred (kind, value, lineno) checks: types, buttons

    def err(self, msg):
        raise RuleError(f"line {self.lineno}: {msg}")

    def call(self, text, registry, kind, bound, allow_negate):
        m = CALL_RE.match(text)
        if not m:
            self.err(f"can't parse {kind} {text!r}")
        neg, name, argstr = m.groups()
        if neg and not allow_negate:
            self.err(f"'!' only works on triggers ({text!r})")

        # v(...) : run the inner trigger/effect on entity v
        if VAR_RE.match(name):
            if argstr is None:
                self.err(f"{name!r} is not a {kind}; to use a variable write {name}(SOMETHING)")
            if name not in bound:
                self.err(f"variable {name!r} is used before anything binds it (e.g. COLLIDE({name}))")
            before = set(bound)
            inner = self.call(argstr.strip(), registry, kind, bound, False)
            var = inner.args[inner.spec.binds].name if inner.spec.binds is not None else None
            if neg and var is not None and var not in before:
                self.err(f"can't bind {var!r} inside a negated trigger ({text!r})")
            if inner.target:
                self.err(f"nested variables aren't supported ({text!r})")
            inner.target, inner.negate = name, bool(neg)
            return inner

        if name not in registry:
            known = ", ".join(sorted(registry))
            self.err(f"unknown {kind} {name!r}. Known: {known}")
        spec = registry[name]
        try:
            args = [parse_arg(a) for a in split_top(argstr, ",")] if argstr and argstr.strip() else []
        except RuleError as err:
            self.err(str(err))
        try:
            inspect.signature(spec.fn).bind(None, None, *args)
        except TypeError:
            params = list(inspect.signature(spec.fn).parameters)[2:]
            self.err(f"{name} takes ({', '.join(params)}), got {len(args)} arg(s)")

        for i, a in enumerate(args):
            k = spec.kinds[i] if i < len(spec.kinds) else None
            if isinstance(a, Random) and k == "count":
                self.err(f"{name} needs a fixed number of frames, not RANDOM")
            if isinstance(a, Random) and k is not None:
                self.err(f"{name}: RANDOM can only stand in for a number, not argument {i + 1}")
            if k in ("bind", "ref"):
                if not (isinstance(a, str) and VAR_RE.match(a)):
                    self.err(f"{name}: argument {i + 1} must be a lowercase variable name, got {a!r}")
                if k == "ref" and a not in bound:
                    self.err(f"variable {a!r} is used before anything binds it (e.g. COLLIDE({a}))")
                if k == "bind" and a not in bound:
                    if neg:
                        self.err(f"can't bind {a!r} inside a negated trigger ({text!r})")
                    bound.add(a)
                args[i] = Var(a)
            elif k == "var":
                self.var_name(name, a, bound, write=True)
            elif k == "compare":
                cm = COMPARE_RE.match(a) if isinstance(a, str) else None
                if not cm:
                    self.err(f"{name} expects a comparison like {name}(ammo > 0), got {a!r}")
                var, op, rhs = cm.groups()
                self.var_name(name, var, bound, write=False)
                try:
                    value = parse_arg(rhs.strip())
                except RuleError as err:
                    self.err(str(err))
                if isinstance(value, str):
                    self.err(f"{name}: compare {var} against a number or RANDOM, got {rhs.strip()!r}")
                args[i] = Compare(var, op, value)
            elif k == "count" and not (isinstance(a, float) and a >= 1 and a == int(a)):
                self.err(f"{name} expects a whole number of frames, 1 or more, got {a!r}")
            elif k == "count_compare":
                cm = COMPARE_RE.match(a) if isinstance(a, str) else None
                if not cm:
                    self.err(f"{name} expects a type and a comparison like {name}(dot == 0), got {a!r}")
                kind_name, op, rhs = cm.groups()
                try:
                    value = parse_arg(rhs.strip())
                except RuleError as err:
                    self.err(str(err))
                if isinstance(value, str):
                    self.err(f"{name}: compare against a number or RANDOM, got {rhs.strip()!r}")
                self.checks.append(("type", kind_name, self.lineno))
                args[i] = Compare(kind_name, op, value)
            elif k == "dir4" and a not in list(DIRS4) + ["RANDOM_DIR", "FACING"]:
                self.err(f"{name} expects UP, DOWN, LEFT, RIGHT, FACING or RANDOM_DIR, got {a!r}")
            elif k == "cell" and a not in list(CELL_DIRS) + ["RANDOM_DIR", "FACING"]:
                self.err(f"{name} expects UP, DOWN, LEFT, RIGHT, FACING, HERE or RANDOM_DIR, got {a!r}")
            elif k == "dir" and a not in list(DIRS4) + [-1, 1]:
                self.err(f"{name} expects UP, DOWN, LEFT, RIGHT, -1 or 1, got {a!r}")
            elif k in ("type", "spawn", "button"):
                self.checks.append((k, a, self.lineno))
        return Call(name, spec, tuple(args), bool(neg))

    def var_name(self, fn, a, bound, write):
        if not (isinstance(a, str) and VAR_RE.match(a)):
            self.err(f"{fn}: {a!r} isn't a var name (lowercase letters, digits, _)")
        if a.startswith("_"):
            if a not in BUILTIN_VARS:
                self.err(f"unknown built-in var {a!r}. Built-ins: {', '.join(BUILTIN_VARS)}"
                         " (your own var names can't start with _)")
            if write and BUILTIN_VARS[a][1] is None:
                self.err(f"{fn}: {a} is read-only")
        elif a in bound:
            self.err(f"{fn}: {a!r} is an entity variable in this rule; to change a var on it write {a}({fn}(...))")


SECTION_RE = re.compile(r"^\[\s*([A-Za-z][A-Za-z0-9_]*|_tile)\s*(?::(.*))?\]$")


def parse_options(text, lineno, sprites):
    """Section options: [name: sprite=walker, hitbox=0.7] or [name: tile, solid=0]."""
    def err(msg):
        raise RuleError(f"line {lineno}: {msg}")
    opts = {}
    for part in split_top(text or "", ","):
        if not part:
            continue
        key, eq, val = (x.strip() for x in part.partition("="))
        key = key.lower()
        if key == "tile" and not eq:
            opts["tile"] = True
        elif key == "sprite" and val:
            if sprites is not None and val not in sprites:
                err(f"no sprite named {val!r}. Sprites: {', '.join(sorted(sprites))}")
            opts["sprite"] = val
        elif key == "hitbox":
            try:
                opts["hitbox"] = float(val)
            except ValueError:
                err(f"hitbox needs a number like hitbox=0.7, got {val!r}")
            if not opts["hitbox"] > 0:
                err("hitbox scales the sprite size (1 = same size, 1.2 = 20% bigger); it must be more than 0")
        elif key == "solid" and val in ("0", "1"):
            opts["solid"] = val == "1"
        elif key == "hud" and val:
            names = val.split()
            for n in names:
                if not VAR_RE.match(n) or (n.startswith("_") and n not in BUILTIN_VARS):
                    err(f"hud lists var names, got {n!r}")
            opts["hud"] = names
        else:
            err(f"unknown section option {part!r}. Options: sprite=NAME, hitbox=N, tile, "
                f"solid=0|1, hud=VAR VAR ...")
    if "hitbox" in opts and opts.get("tile"):
        err("tiles use their whole cell; hitbox=... only applies to entities")
    return opts


def load_rules(path, engine_types=(), sprites=None):
    """Parse a rules file.

    engine_types: entity types the game defines itself (e.g. _tile).
    sprites: names in the sprite library, to check sprite= options (None: don't check).
    """
    rs = RuleSet()
    section = None
    checks = []
    with open(path, encoding="utf-8") as f:
        for lineno, raw in enumerate(f, 1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if line.startswith("[") and line.endswith("]"):
                m = SECTION_RE.match(line)
                if not m:
                    raise RuleError(f"line {lineno}: expected [type] or [type: options], got {line!r}")
                section = m.group(1).lower()
                rs.sections.setdefault(section, [])
                opts = parse_options(m.group(2), lineno, sprites)
                if section == "_tile":
                    if set(opts) - {"sprite"}:
                        raise RuleError(f"line {lineno}: [_tile] only takes sprite=NAME")
                    opts["tile"] = True
                if opts:
                    rs.options.setdefault(section, {}).update(opts)
                continue
            if line.upper().startswith("BIND "):
                name, sep, keys = line[5:].partition(":")
                if not sep or not keys.split():
                    raise RuleError(f"line {lineno}: BIND needs 'BIND name: KEY KEY ...'")
                codes = set()
                for k in keys.split():
                    code = key_code(k)
                    if code is None:
                        raise RuleError(f"line {lineno}: unknown key {k!r}")
                    codes.add(code)
                rs.bindings[name.strip()] = codes
                continue
            if line.upper().startswith("BUFFER") and line[6:7] in (" ", ":"):
                names, sep, frames = line[6:].partition(":")
                names = names.split()
                try:
                    n = float(frames)
                except ValueError:
                    n = -1
                if not sep or not names or n < 0 or n != int(n):
                    raise RuleError(f"line {lineno}: BUFFER needs 'BUFFER name name ...: frames', "
                                    f"frames a whole number 0 or more")
                for name in names:
                    if name in rs.buffers:
                        raise RuleError(f"line {lineno}: {name!r} is already in a BUFFER line")
                    rs.buffers[name] = (lineno, int(n))
                    checks.append(("buffer", name, lineno))
                continue
            if line.upper().startswith("COYOTE") and line[6:7] in (" ", ":"):
                names, sep, frames = line[6:].partition(":")
                names = names.split()
                try:
                    n = float(frames)
                except ValueError:
                    n = -1
                if not sep or not names or n < 0 or n != int(n):
                    raise RuleError(f"line {lineno}: COYOTE needs 'COYOTE type type ...: frames', "
                                    f"frames a whole number 0 or more")
                for name in names:
                    if name in rs.coyote:
                        raise RuleError(f"line {lineno}: {name!r} is already in a COYOTE line")
                    rs.coyote[name] = int(n)
                    checks.append(("type", name, lineno))
                    checks.append(("coyote", name, lineno))
                continue
            if "->" not in line:
                raise RuleError(f"line {lineno}: expected 'TRIGGER -> EFFECT', got {line!r}")
            if section is None:
                raise RuleError(f"line {lineno}: rule outside of a [section] such as [player]")
            lhs, rhs = line.split("->", 1)
            p = Parser(lineno, checks)
            bound = {"self"}
            trigs = [p.call(t, TRIGGERS, "trigger", bound, True) for t in split_top(lhs, "&")]
            effs = [p.call(e, EFFECTS, "effect", bound, False) for e in split_top(rhs, ",")]
            if rs.is_tile(section):
                raise RuleError(f"line {lineno}: [{section}] is a tile type; tiles don't run rules")
            rs.sections[section].append(Rule(trigs, effs, line, lineno))

    for name in rs.sections:
        if rs.is_tile(name) and rs.sections[name]:
            raise RuleError(f"[{name}] is a tile type; tiles don't run rules")
    types = set(rs.sections) | set(engine_types)
    for kind, value, lineno in checks:
        if kind in ("type", "spawn") and value not in types:
            raise RuleError(f"line {lineno}: unknown entity type {value!r}. Known: {', '.join(sorted(types))}")
        if kind == "spawn" and value.startswith("_"):
            raise RuleError(f"line {lineno}: can't SPAWN engine type {value!r}")
        if kind == "spawn" and rs.is_tile(value):
            raise RuleError(f"line {lineno}: can't SPAWN or BECOME tile type {value!r}")
        if kind == "spawn" and value == "player":
            raise RuleError(f"line {lineno}: can't SPAWN or BECOME the player")
        if kind == "coyote" and (rs.is_tile(value) or value.startswith("_")):
            raise RuleError(f"line {lineno}: COYOTE is for entity types; {value!r} is a tile type")
        if kind == "buffer" and value not in rs.bindings:
            raise RuleError(f"line {lineno}: BUFFER lists BIND names; {value!r} has no BIND line")
        if kind == "button" and not (isinstance(value, str) and (value in rs.bindings or key_code(value))):
            raise RuleError(f"line {lineno}: {value!r} is not a BIND name or key name")
    return rs

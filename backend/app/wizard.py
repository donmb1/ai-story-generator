"""Story-Konfigurator: Schritte, Auswahl-Validierung, Prompt-Bau.

Die Auswahl ist eine geordnete Liste von (step_id, option_id). Nur IDs aus
wizard.json werden akzeptiert – vom Kindle kommt nie freier Text.
Bei Mehrfachauswahl ("multi") ist der Wert "id1+id2", leer heißt: keine.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path

WIZARD_FILE = Path(__file__).with_name("wizard.json")
RANDOM_ID = "_zufall"
MULTI_SEP = "+"


@dataclass(frozen=True)
class Option:
    id: str
    label: str
    prompt: str
    kids: bool = False
    words: int | None = None
    variants: tuple[str, ...] = ()  # eine davon ersetzt zufällig den prompt
    ideas: tuple[str, ...] = ()     # eine davon wird als Ansatz mitgegeben
    avoid: str = ""                 # was nicht schon wieder passieren soll


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    short: str
    options: tuple[Option, ...]
    when: dict[str, list[str]] | None = None
    multi: int = 0  # > 0: bis zu so viele Optionen wählbar
    default: str = ""  # für alte gespeicherte Auswahlen, denen dieser Schritt fehlt

    def option(self, option_id: str) -> Option | None:
        return next((o for o in self.options if o.id == option_id), None)

    def picks(self, value: str) -> list[Option] | None:
        """Mehrfachauswahl auflösen; None bei ungültigem Wert."""
        ids = value.split(MULTI_SEP) if value else []
        if len(ids) > self.multi or len(set(ids)) != len(ids):
            return None
        opts = [self.option(i) for i in ids]
        return None if None in opts else opts

    def valid(self, value: str) -> bool:
        return self.picks(value) is not None if self.multi else self.option(value) is not None

    def random_value(self, rng: random.Random) -> str:
        if not self.multi:
            return rng.choice(self.options).id
        k = rng.randint(0, min(2, self.multi, len(self.options)))
        return MULTI_SEP.join(o.id for o in rng.sample(self.options, k))


class Wizard:
    def __init__(self, path: Path = WIZARD_FILE):
        raw = json.loads(path.read_text(encoding="utf-8"))
        names = [n for n in raw.get("names", []) if isinstance(n, str) and n.strip()]
        steps = []
        for s in raw["steps"]:
            opts = [
                Option(
                    id=o["id"],
                    label=o["label"],
                    prompt=o.get("prompt", ""),
                    kids=bool(o.get("kids", False)),
                    words=o.get("words"),
                    variants=tuple(o.get("variants", ())),
                    ideas=tuple(o.get("ideas", ())),
                    avoid=o.get("avoid", ""),
                )
                for o in s["options"]
            ]
            if s.get("names_as_options"):
                opts = [
                    Option(id=f"name:{i}", label=n, prompt=f"ein Kind namens {n}")
                    for i, n in enumerate(names)
                ] + opts
            steps.append(Step(id=s["id"], title=s["title"], short=s.get("short", s["title"]), options=tuple(opts),
                              when=s.get("when"), multi=int(s.get("multi", 0)),
                              default=s.get("default", "")))
        self.steps: tuple[Step, ...] = tuple(steps)
        self._by_id = {s.id: s for s in self.steps}
        self.spice: dict[str, list[str]] = raw.get("spice", {})

    def step(self, step_id: str) -> Step | None:
        return self._by_id.get(step_id)

    @staticmethod
    def _applies(step: Step, sel: dict[str, str]) -> bool:
        if not step.when:
            return True
        return all(sel.get(k) in allowed for k, allowed in step.when.items())

    def next_step(self, sel: list[list[str]]) -> Step | None:
        chosen = dict(sel)
        for step in self.steps:
            if step.id not in chosen and self._applies(step, chosen):
                return step
        return None

    def validate(self, sel: list[list[str]]) -> list[list[str]]:
        """Wirft ValueError bei unbekannten Schritten/Optionen oder falscher Reihenfolge."""
        clean: list[list[str]] = []
        for item in sel:
            if not (isinstance(item, (list, tuple)) and len(item) == 2):
                raise ValueError("bad selection item")
            step_id, opt_id = str(item[0]), str(item[1])
            expected = self.next_step(clean)
            if expected is None or expected.id != step_id:
                raise ValueError(f"unexpected step {step_id!r}")
            if not expected.valid(opt_id):
                raise ValueError(f"unknown option {opt_id!r} for {step_id!r}")
            clean.append([step_id, opt_id])
        return clean

    def upgrade(self, sel: list[list[str]]) -> list[list[str]]:
        """Gespeicherte Auswahl an neue Schritte anpassen: fehlende Mehrfachauswahl = keine, sonst der Standardwert."""
        given = {str(s): str(o) for s, o in sel}
        out: list[list[str]] = []
        while (step := self.next_step(out)) is not None:
            if step.id in given:
                out.append([step.id, given[step.id]])
            elif step.multi:
                out.append([step.id, ""])
            elif step.default:
                out.append([step.id, step.default])
            else:
                raise ValueError(f"missing step {step.id!r}")
        return self.validate(out)

    def complete(self, sel: list[list[str]]) -> bool:
        return self.next_step(sel) is None

    def randomize(self, sel: list[list[str]] | None = None, rng: random.Random | None = None) -> list[list[str]]:
        """Füllt alle offenen Schritte zufällig auf."""
        rng = rng or random.Random()
        out = [list(x) for x in (sel or [])]
        while (step := self.next_step(out)) is not None:
            out.append([step.id, step.random_value(rng)])
        return out

    def from_dict(self, d: dict[str, str]) -> list[list[str]]:
        """JSON-API: {"genre": "kinder", ...} -> geordnete, validierte Liste. Fehlendes wird zufällig ergänzt."""
        out: list[list[str]] = []
        while (step := self.next_step(out)) is not None:
            opt = d.get(step.id)
            if opt is None or opt == RANDOM_ID:
                opt = step.random_value(random.Random())
            out.append([step.id, opt])
        unknown = set(d) - {s for s, _ in out}
        if unknown:
            raise ValueError(f"unknown or inapplicable steps: {sorted(unknown)}")
        return self.validate(out)

    def labels(self, sel: list[list[str]]) -> list[tuple[str, str]]:
        out = []
        for step_id, opt_id in sel:
            step = self.step(step_id)
            if step and step.multi:
                picks = step.picks(opt_id)
                if picks is not None:
                    out.append((step.short, ", ".join(o.label for o in picks) or "keine"))
                continue
            opt = step.option(opt_id) if step else None
            if step and opt:
                out.append((step.short, opt.label))
        return out

    def is_kids(self, sel: list[list[str]]) -> bool:
        genre = dict(sel).get("genre")
        step = self.step("genre")
        opt = step.option(genre) if step and genre else None
        return bool(opt and opt.kids) or "alter" in dict(sel)

    def target_words(self, sel: list[list[str]]) -> int:
        step = self.step("laenge")
        opt = step.option(dict(sel).get("laenge", "")) if step else None
        return (opt.words if opt and opt.words else 1200)

    def build_prompt(self, sel: list[list[str]], rng: random.Random | None = None,
                     recent_titles: list[str] | None = None) -> str:
        """Ohne rng: nur die Auswahl (deterministisch). Mit rng kommen Zufalls-Zutaten dazu,
        damit dieselbe Auswahl nicht immer dieselbe Geschichte ergibt."""
        chosen = dict(sel)
        used: list[Option] = []
        cache: dict[str, str] = {}

        def p(step_id: str) -> str:
            if step_id not in cache:
                cache[step_id] = text_for(step_id)
            return cache[step_id]

        def text_for(step_id: str) -> str:
            step = self.step(step_id)
            if step and step.multi:
                picks = step.picks(chosen.get(step_id, "")) or []
                return ", ".join(o.prompt for o in picks if o.prompt)
            opt = step.option(chosen.get(step_id, "")) if step else None
            if opt is None:
                return ""
            used.append(opt)
            return rng.choice(opt.variants) if rng and opt.variants else opt.prompt

        parts = [f"Schreibe {p('genre') or 'eine Geschichte'}"]
        if p("alter"):
            parts.append(p("alter"))
        if p("thema"):
            parts.append(f"Thema: {p('thema')}")
        if p("held"):
            parts.append(f"Hauptfigur: {p('held')}")
        if p("neben"):
            parts.append(f"Nebenfiguren: {p('neben')}")
        if p("stimmung"):
            parts.append(f"Stimmung: {p('stimmung')}")
        if p("botschaft"):
            parts.append(f"Unaufdringliche Botschaft: {p('botschaft')}")
        parts.append(f"Länge: {p('laenge') or 'etwa 1200 Wörter'}")
        text = ".\n".join(parts) + "."
        if rng is None:
            return text

        # Genau ein Aufhänger: entweder ein Ansatz zu einer gewählten Option oder ein allgemeines Handlungsmuster
        extra = []
        sp = self.spice
        with_ideas = [o for o in used if o.ideas]
        if with_ideas:
            opt = rng.choice(with_ideas)
            extra.append(f"Möglicher Ansatz zu „{opt.label}“ (oder ein eigener, ebenso ungewöhnlicher): {rng.choice(opt.ideas)}")
        elif sp.get("plots"):
            extra.append(f"Handlungsmuster: {rng.choice(sp['plots'])}")
        extra += [f"Zu „{o.label}“: {o.avoid}" for o in used if o.avoid]
        if sp.get("settings") and rng.random() < 0.6:
            extra.append(f"Schauplatz oder Zeitpunkt, falls es passt: {rng.choice(sp['settings'])}")
        if sp.get("props") and rng.random() < 0.6:
            extra.append(f"Gegenstand, der eine Rolle spielt: {rng.choice(sp['props'])}")
        if sp.get("names"):
            names = ", ".join(rng.sample(sp["names"], min(4, len(sp["names"]))))
            extra.append(f"Falls Figuren noch Namen brauchen, nimm welche aus: {names}")
        if recent_titles:
            titles = "; ".join(t[:60] for t in recent_titles[:12])
            extra.append("Diese Geschichten gab es schon – deine muss sich in Idee, Schauplatz, Einstieg und Schluss "
                         f"deutlich davon unterscheiden: {titles}")
        return text + "\n\nDamit die Geschichte nicht wie alle anderen wird:\n- " + "\n- ".join(extra)


def free_prompt(prompt: str, length: str) -> str:
    """Für die JSON-API mit freiem Prompt (nicht vom Kindle genutzt)."""
    words = {"short": 600, "medium": 1200, "long": 2200}.get(length, 1200)
    return f"Schreibe eine Geschichte zu folgender Idee: {prompt}\nLänge: etwa {words} Wörter."

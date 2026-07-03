#!/usr/bin/env python3
"""Curses TUI for the hybrid (DNS + RDAP) domain checker.

Layout — two columns:

    +-------------------------+------------------+
    |  Input  (card)          |  Zones           |
    +-------------------------+  (sidebar:       |
    |  Results (card)         |   filter +       |
    |                         |   checkbox list) |
    +-------------------------+------------------+

Type a name in the input; checking runs automatically ~1s after your last
keystroke (debounced), across every selected zone, via the fast hybrid
checker. Press Right to jump into the zones sidebar; Left to come back.

Run:  python -m domaincheck

Keys:
  ----- input -----
  type / Backspace   edit name (auto-checks 1s after last change)
  Enter              check now
  Right              go to zones sidebar
  Down               go to results
  ----- zones sidebar -----
  type / Backspace   filter the zone list
  Up / Down          move highlight
  Space / Enter      toggle zone (re-checks after 1s)
  Ctrl+A / Ctrl+X    toggle all filtered / clear all
  Left               back to input
  ----- results -----
  Up / Down          scroll
  f                  cycle filter: all / available / taken / errors
  Left               back to input
  ----- global -----
  Tab                cycle focus     Ctrl+Q  quit
"""

from __future__ import annotations

import curses
import locale
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from curses.textpad import rectangle

from .checker import DomainChecker
from .idn import to_unicode
from .models import CheckResult, Status

COMMON = ["com", "dev", "net", "app", "io", "gg", "ai", "org", "co", "xyz",
          "me", "tech", "info", "biz", "online", "site"]
DEFAULT_ON = {"com"}

DEBOUNCE = 1.0        # seconds of idle before an auto-check fires
PENDING = object()
SPINNER = "|/-\\"

# Result view filters, cycled with 'f' in the results pane.
RESULT_FILTERS = ["all", "available", "taken", "errors"]

STATUS_STYLE = {
    Status.FREE:          ("FREE ", 1),
    Status.TAKEN:         ("taken", 2),
    Status.RATE_LIMITED:  ("rate ", 3),
    Status.NETWORK_ERROR: ("neterr", 3),
    Status.HTTP_ERROR:    ("http ", 3),
    Status.NO_RDAP:       ("no-rdap", 4),
    Status.INVALID:       ("inval", 4),
}


class App:
    def __init__(self, stdscr):
        self.scr = stdscr
        self.checker = DomainChecker()  # hybrid DNS+RDAP by default

        all_tlds = self.checker.all_tlds()   # full delegated set (incl. DNS-only ccTLDs)
        rest = [z for z in all_tlds if z not in COMMON]
        self.zones = list(dict.fromkeys(COMMON + rest))
        # Native-script label per zone for display (e.g. xn--80asehdb -> онлайн).
        self.zone_display = {z: to_unicode(z) for z in self.zones}

        self.selected = set(DEFAULT_ON)
        self.zone_filter = ""
        self.zone_idx = 0
        self.zone_scroll = 0

        self.input = ""
        self.focus = "input"          # input | results | zones

        self.lock = threading.Lock()
        self.results: dict[str, object] = {}
        self.order: list[str] = []
        self.checking = False
        self.gen = 0
        self.scroll = 0
        self.result_filter = "all"
        self.tick = 0
        self.message = "Type a name — auto-checks after 1s."

        # debounce state
        self.dirty = False
        self.dirty_at = 0.0

    # -- debounce -----------------------------------------------------------

    def mark_dirty(self):
        self.dirty = True
        self.dirty_at = time.monotonic()

    def maybe_autorun(self):
        if not self.dirty or time.monotonic() - self.dirty_at < DEBOUNCE:
            return
        self.dirty = False
        if not self.input.strip():
            with self.lock:
                self.order, self.results = [], {}
            self.message = "Type a name — auto-checks after 1s."
            return
        self.start_check()

    # -- zones --------------------------------------------------------------

    def filtered_zones(self):
        f = self.zone_filter.lower()
        if not f:
            return self.zones
        # Match on the ASCII (xn--) form or the decoded native-script form.
        return [z for z in self.zones
                if f in z or f in self.zone_display[z].lower()]

    # -- checking -----------------------------------------------------------

    def start_check(self):
        names = [n for n in re.split(r"[\s,]+", self.input.strip()) if n]
        zones = [z for z in self.zones if z in self.selected]
        if not names:
            self.message = "Type at least one name first."
            return
        if not zones:
            self.message = "Select at least one zone (press Right)."
            return

        bases = [n.split(".", 1)[0] for n in names]
        domains = [f"{b}.{z}" for b in bases for z in zones]

        with self.lock:
            self.gen += 1
            gen = self.gen
            self.order = domains
            self.results = {d: PENDING for d in domains}
            self.checking = True
            self.scroll = 0
            self.message = f"Checking {len(domains)} domain(s)..."

        threading.Thread(target=self._worker, args=(gen, domains), daemon=True).start()

    def _worker(self, gen, domains):
        try:
            with ThreadPoolExecutor(max_workers=16) as pool:
                futs = {pool.submit(self.checker.inspect, d): d for d in domains}
                for fut in as_completed(futs):
                    d = futs[fut]
                    try:
                        res = fut.result()
                    except Exception as e:
                        res = CheckResult(d, Status.NETWORK_ERROR, None, str(e))
                    with self.lock:
                        if gen != self.gen:
                            return
                        self.results[d] = res
        finally:
            with self.lock:
                if gen == self.gen:
                    self.checking = False
                    free = sum(1 for r in self.results.values()
                               if isinstance(r, CheckResult) and r.status is Status.FREE)
                    self.message = f"Done. {free} free of {len(domains)}."

    # -- key handling -------------------------------------------------------

    def handle_key(self, ch):
        if ch == 17:            # Ctrl+Q
            return False
        if ch == 9:             # Tab
            self.focus = {"input": "results", "results": "zones", "zones": "input"}[self.focus]
            return True
        if ch == curses.KEY_RESIZE:
            return True

        if self.focus == "input":
            self._key_input(ch)
        elif self.focus == "results":
            self._key_results(ch)
        else:
            self._key_zones(ch)
        return True

    def _key_input(self, ch):
        if ch in (10, 13, curses.KEY_ENTER):
            self.dirty = False
            self.start_check()
        elif ch == curses.KEY_RIGHT:
            self.focus = "zones"
        elif ch == curses.KEY_DOWN:
            self.focus = "results"
        elif ch in (curses.KEY_BACKSPACE, 127, 8):
            self.input = self.input[:-1]
            self.mark_dirty()
        elif ch == 21:          # Ctrl+U
            self.input = ""
            self.mark_dirty()
        elif 32 <= ch < 127:
            self.input += chr(ch)
            self.mark_dirty()

    def _key_results(self, ch):
        if ch == curses.KEY_UP:
            self.scroll = max(0, self.scroll - 1)
        elif ch == curses.KEY_DOWN:
            self.scroll += 1
        elif ch == curses.KEY_RIGHT:
            self.focus = "zones"
        elif ch == curses.KEY_LEFT:
            self.focus = "input"
        elif ch in (ord("f"), ord("F")):
            i = RESULT_FILTERS.index(self.result_filter)
            self.result_filter = RESULT_FILTERS[(i + 1) % len(RESULT_FILTERS)]
            self.scroll = 0

    def _passes_filter(self, res):
        mode = self.result_filter
        if mode == "all":
            return True
        if res is PENDING:
            return False
        if mode == "available":
            return res.status is Status.FREE
        if mode == "taken":
            return res.status is Status.TAKEN
        if mode == "errors":
            return res.status.is_error
        return True

    def _key_zones(self, ch):
        flt = self.filtered_zones()
        if ch == curses.KEY_LEFT:
            self.focus = "input"
        elif ch in (curses.KEY_BACKSPACE, 127, 8):
            self.zone_filter = self.zone_filter[:-1]
            self.zone_idx = self.zone_scroll = 0
        elif ch == 1:           # Ctrl+A toggle all filtered
            fset = set(flt)
            self.selected = (self.selected - fset) if fset <= self.selected else (self.selected | fset)
            self.mark_dirty()
        elif ch == 24:          # Ctrl+X clear
            self.selected.clear()
            self.mark_dirty()
        elif ch == curses.KEY_UP:
            self.zone_idx = max(0, self.zone_idx - 1)
        elif ch == curses.KEY_DOWN:
            self.zone_idx = min(max(0, len(flt) - 1), self.zone_idx + 1)
        elif ch in (ord(" "), 10, 13, curses.KEY_ENTER):
            if flt:
                self.selected.symmetric_difference_update({flt[self.zone_idx]})
                self.mark_dirty()
        elif 33 <= ch < 127:    # printable (not space) -> extend filter
            self.zone_filter += chr(ch)
            self.zone_idx = self.zone_scroll = 0

    # -- rendering ----------------------------------------------------------

    def _put(self, y, x, text, attr=0, maxw=None):
        h, w = self.scr.getmaxyx()
        if not (0 <= y < h and 0 <= x < w):
            return
        limit = w - x - 1 if maxw is None else min(maxw, w - x - 1)
        if limit > 0:
            self.scr.addnstr(y, x, text, limit, attr)

    def _box(self, uly, ulx, lry, lrx, title, focused):
        try:
            rectangle(self.scr, uly, ulx, lry, lrx)
        except curses.error:
            pass
        attr = curses.A_REVERSE | curses.A_BOLD if focused else curses.A_BOLD
        self._put(uly, ulx + 2, f" {title} ", attr, maxw=lrx - ulx - 3)

    def draw(self):
        scr = self.scr
        scr.erase()
        h, w = scr.getmaxyx()

        if w < 44 or h < 12:
            self._put(0, 0, "Terminal too small — enlarge the window.")
            scr.noutrefresh(); curses.doupdate()
            return

        self._put(0, 0, " RDAP + DNS Domain Checker ", curses.A_REVERSE | curses.A_BOLD)

        sidebar_w = max(20, min(32, w // 3))
        sidebar_x = w - sidebar_w
        left_right = sidebar_x - 1        # right border column of left cards
        li_x, li_r = 1, left_right - 1    # left inner x range [li_x, li_r]

        # -- Input card (top-left) ---------------------------------------
        in_top, in_bot = 1, 4
        self._box(in_top, 0, in_bot, left_right, "Input", self.focus == "input")
        cursor = "_" if self.focus == "input" else ""
        self._put(in_top + 1, li_x + 1, "> " + self.input + cursor,
                  0, maxw=li_r - li_x)
        self._put(in_top + 2, li_x + 1, self.message, curses.color_pair(5),
                  maxw=li_r - li_x)

        # -- Results card (bottom-left) ----------------------------------
        with self.lock:
            order = list(self.order)
            snapshot = dict(self.results)
        shown = [d for d in order if self._passes_filter(snapshot.get(d, PENDING))]
        res_top, res_bot = in_bot + 1, h - 2
        if self.result_filter == "all":
            title = f"Results ({len(order)})"
        else:
            title = f"Results ({len(shown)}/{len(order)}) · {self.result_filter}"
        self._box(res_top, 0, res_bot, left_right, title, self.focus == "results")
        avail = res_bot - res_top - 1
        if avail > 0 and len(shown) > avail:
            self.scroll = max(0, min(self.scroll, len(shown) - avail))
        else:
            self.scroll = 0
        view = shown[self.scroll:self.scroll + avail] if avail > 0 else []
        for row, domain in enumerate(view):
            res = snapshot.get(domain, PENDING)
            disp = to_unicode(domain)
            y = res_top + 1 + row
            if res is PENDING:
                spin = SPINNER[self.tick % len(SPINNER)]
                self._put(y, li_x + 1, f"{spin} {disp}", curses.color_pair(3),
                          maxw=li_r - li_x)
            else:
                label, cp = STATUS_STYLE.get(res.status, ("?", 4))
                code = f" ({res.http_code})" if res.http_code else ""
                self._put(y, li_x + 1, f"{label:<6} {disp}{code}",
                          curses.color_pair(cp), maxw=li_r - li_x)

        # -- Zones sidebar (right column) --------------------------------
        s_top, s_bot = 1, h - 2
        self._box(s_top, sidebar_x, s_bot, w - 1,
                  f"Zones · {len(self.selected)} on", self.focus == "zones")
        si_x = sidebar_x + 1
        si_w = (w - 2) - si_x + 1

        zfocus = self.focus == "zones"
        filt = "/" + self.zone_filter + ("_" if zfocus else "")
        self._put(s_top + 1, si_x, filt,
                  curses.color_pair(5) if zfocus else curses.A_DIM, maxw=si_w)

        flt = self.filtered_zones()
        list_top = s_top + 2
        list_rows = s_bot - list_top
        if flt:
            self.zone_idx = min(self.zone_idx, len(flt) - 1)
            if self.zone_idx < self.zone_scroll:
                self.zone_scroll = self.zone_idx
            elif self.zone_idx >= self.zone_scroll + list_rows:
                self.zone_scroll = self.zone_idx - list_rows + 1
        for r in range(list_rows):
            i = self.zone_scroll + r
            if i >= len(flt):
                break
            z = flt[i]
            mark = "x" if z in self.selected else " "
            disp = self.zone_display[z]
            name = disp if len(disp) <= si_w - 5 else disp[:si_w - 6] + "…"
            attr = 0
            if zfocus and i == self.zone_idx:
                attr = curses.A_REVERSE
            elif z in self.selected:
                attr = curses.color_pair(1)
            self._put(list_top + r, si_x, f"[{mark}] .{name}", attr, maxw=si_w)

        # -- Footer -------------------------------------------------------
        self._put(h - 1, 0,
                  "Tab focus · →/← zones/back · Space toggle · f filter results · Ctrl+Q quit",
                  curses.A_DIM)

        scr.noutrefresh()
        curses.doupdate()

    # -- loop ---------------------------------------------------------------

    def run(self):
        curses.curs_set(0)
        self.scr.timeout(120)
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_GREEN, -1)
        curses.init_pair(2, curses.COLOR_RED, -1)
        curses.init_pair(3, curses.COLOR_YELLOW, -1)
        curses.init_pair(4, curses.COLOR_MAGENTA, -1)
        curses.init_pair(5, curses.COLOR_CYAN, -1)

        while True:
            self.tick += 1
            self.maybe_autorun()
            self.draw()
            try:
                ch = self.scr.getch()
            except KeyboardInterrupt:
                break
            if ch == -1:
                continue
            if not self.handle_key(ch):
                break


def main():
    locale.setlocale(locale.LC_ALL, "")  # enable wide/native-script rendering
    curses.wrapper(lambda scr: App(scr).run())


if __name__ == "__main__":
    main()

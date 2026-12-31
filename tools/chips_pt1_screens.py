# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/chips_pt1_screens.py OUT_FOLDER TAG - Round CHIPS-PT1's pictures: Light-Paws wearing Auras (five gained keywords, three
counters, 6/6, 2 damage) on my battlefield of the recorded "main1_lands" position, at 1360x840 @200% and 1920x1080 @100%; the whole
table and the card cut out at 3x. Card pictures from the local cache only (a stand-in face where there is none)."""
import copy
import os
import sys
import tempfile

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("MANTICORE_SKIP_LIVE", "1")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MANTICORE_DATA_DIR", tempfile.mkdtemp(prefix="chips_screens_"))

import pygame  # noqa: E402

import forge_table as ft  # noqa: E402
from tests.forge_fake import FakeSession, StubStore, load_log, load_state  # noqa: E402
from tests.test_chips_pt1 import light_paws  # noqa: E402


def main(out, tag):
    os.makedirs(out, exist_ok=True)
    for size, scale in (((1360, 840), 2.0), ((1920, 1080), 1.0)):
        st = copy.deepcopy(load_state("main1_lands"))
        bf = st["players"][0]["zones"]["battlefield"]
        for i, c in enumerate(bf):
            if c["id"] == 22:
                bf[i] = light_paws(id=22, damage=2)
        gui = ft.ForgeTable(FakeSession(st, load_log()), StubStore(), settings_path=None, window_size=size)
        gui.text_scale = scale
        gui.animations = False
        gui.current_bg = "citadel"
        for _ in range(3):
            gui.sync()
            gui.render()
        name = f"{tag}_{size[0]}x{size[1]}_{int(scale * 100)}"
        pygame.image.save(gui.screen, os.path.join(out, name + ".png"))
        rect = next(r for r, kind, d in gui.hits if kind == "card" and d["card"]["id"] == 22).inflate(8, 8)
        rect = rect.clip(gui.screen.get_rect())
        crop = pygame.transform.scale_by(gui.screen.subsurface(rect).copy(), 3)
        pygame.image.save(crop, os.path.join(out, name + "_card.png"))
        print(name, rect)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])

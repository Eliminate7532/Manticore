# SPDX-License-Identifier: GPL-3.0-or-later
"""Round SEALED1: pictures of the Sealed window (setup, the reveal, the decks, the builder, the deck screen) at five sizes,
headless, stand-in card faces. python tools/sealed1_screens.py <folder>"""
import os, sys, tempfile, shutil
os.environ.setdefault("SDL_VIDEODRIVER","dummy"); os.environ.setdefault("SDL_AUDIODRIVER","dummy")
os.environ["MANTICORE_DATA_DIR"]=tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from unittest import mock
import pygame
import forge_table as ft, forge_client as fc, draft_pod as dp, sealed_screens as ss
from tests.forge_fake import StubStore
from tests.test_deck_screen import FakeLauncher
from tests.test_forge_table import click, frame
OUT=sys.argv[1]
tmp=tempfile.mkdtemp(); pods=os.path.join(tmp,'pods'); libd=os.path.join(tmp,'lib'); samples=os.path.join(tmp,'s'); os.makedirs(samples)
shutil.copy('sample_decks/standard_red_aggro.txt', samples)
dp.pods_dir=lambda: pods
for size,scale in [((1360,840),1.0),((1360,840),2.0),((1024,640),1.0),((1920,1080),1.0),((4096,2019),1.75)]:
    g=ft.ForgeTable(fc.ForgeSession("",[]),StubStore(),settings_path=None,window_size=size,launcher=FakeLauncher(),deck_dirs=(libd,samples,tmp))
    g.text_scale=scale
    g.open_boot(splash=False); frame(g,2)
    click(g, next(r for r,n in g.boot.buttons if n=="draft").center)
    frame(g,2)
    flow=g.modal
    click(g, next(r for r,n in flow.buttons if n=="mode_sealed").center)
    flow=g.modal; assert isinstance(flow, ss.SealedFlow), flow
    frame(g,2)
    tag=f"{size[0]}x{size[1]}_{int(scale*100)}"
    pygame.image.save(g.screen, f"{OUT}/setup_{tag}.png")
    click(g, next(r for r,n in flow.buttons if n=="start").center)
    flow.opening and flow.opening.join(); frame(g,2)
    print(tag, flow.stage, flow.message, len(flow.pod.pool(0)) if flow.pod else None)
    pygame.image.save(g.screen, f"{OUT}/open_{tag}.png")
    flow.to_decks(g); frame(g,2)
    pygame.image.save(g.screen, f"{OUT}/decks_{tag}.png")
    flow.to_build(g); frame(g,2)
    pygame.image.save(g.screen, f"{OUT}/build_{tag}.png")
    flow.build_done(g); frame(g,2)
    click(g, next(r for r,n in flow.buttons if n=="gauntlet").center); frame(g)
    click(g, next(r for r,n in flow.buttons if n=="save").center); frame(g,2)
    print(' saved', g.sealed_gauntlet and len(g.sealed_gauntlet['opps']), g.menu and g.menu.mine_id)
    pygame.image.save(g.screen, f"{OUT}/menu_{tag}.png")
    with mock.patch.object(ft.pygame,"quit"): g.shutdown()

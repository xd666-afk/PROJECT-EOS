"""Optional browser smoke test. Requires Playwright and installed Edge.
Run from the checkout with python scripts/check_observer_ui.py.
"""
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import live_server


def check(page, url):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.set_default_timeout(9000)
    page.goto(url)
    page.click("#archiveStart")
    page.wait_for_selector("#atlasDialog[open]")
    page.keyboard.press("Escape")
    page.click("#continueBtn")
    page.wait_for_function("gameLoaded && STATE?.paused && realmLabels.length")
    # Compare the same settlement on cloned snapshots, leaving the save intact.
    assert page.evaluate("""() => {
        const original=STATE;
        function grow(population, isolate=false){
            STATE=structuredClone(original);
            const city=Object.values(STATE.countries).flatMap(c=>c.cities)[0];
            city.population=population;
            if(isolate)for(const t of city.tiles_detail)t.water=true;
            render(true);
            return {...settlements.bounds(city.city_id)};
        }
        try{
            const village=grow(1500),town=grow(35000);
            const stable=village.lots===town.lots && village.count<town.count;
            const cached=town.canvas===grow(35000).canvas;
            const country=Object.values(STATE.countries).find(c=>c.cities?.length);
            const city=country.cities[0],snapshot=STATE;
            function epoch(index,known){
                STATE=structuredClone(snapshot);
                const c=Object.values(STATE.countries).find(c=>c.cities?.length);
                c.era={index};c.research.known=known;
                render(true);
                return {...settlements.bounds(city.city_id)};
            }
            const early=epoch(2,[]),steam=epoch(7,['steam_power']),modern=epoch(8,['steam_power']);
            if(early.age!==0||early.stacks.length||steam.age!==4||modern.age!==5||
               early.canvas===steam.canvas||early.lots!==modern.lots)return false;
            const cell=(col,row)=>({col,row,kind:'road'});
            const chains=roadChainsFromCells([cell(0,0),cell(1,0),cell(0,1)]);
            if(chains.reduce((n,c)=>n+c.chain.length-1,0)!==2)return false;
            const island=grow(90000,true);
            return stable && cached && island.lots.every(p=>Math.hypot(p.a,p.b)<1.002);
        }finally{STATE=original;render(true);}
    }""")
    # A satellite repaint must preserve tile picking and the data layers.
    assert page.evaluate("""() => {
        const rect=canvas.getBoundingClientRect(), original=mapMode;
        const base=atlas.base, tiles=JSON.stringify(WORLD.tiles);
        for(const mode of ['political','rain','terrain','resources','routes','logistics',original]){
            mapMode=mode;
            render(true);
        }
        const hit=WORLD.tiles.every(t=>{
            const p=nearestTile(rect.left+baseOffX+panX+cx(t)*zoom*fitScale,
                                rect.top+baseOffY+panY+cy(t)*zoom*fitScale);
            return p && p[0]===t[0] && p[1]===t[1];
        });
        return hit && base===atlas.base && atlas.grid.length===WORLD.metadata.grid_height &&
               JSON.stringify(WORLD.tiles)===tiles;
    }""")
    assert page.locator("#primaryRail button:visible").count() == 6
    page.click("[data-index=options]")
    page.select_option("#stageScale", "115")
    page.keyboard.press("Escape")
    assert page.evaluate("!pauseOpen")
    for index, option, panel in (
        ("foreign", "#relationsAtlas", "#atlasDialog"),
        ("civil", "[data-watch]", "#nationalBrief"),
        ("civil", "[data-deck=tech]", "#techModal"),
        ("civil", "[data-deck=city]", "#cityModal"),
    ):
        page.click(f"[data-index={index}]")
        page.locator(option).first.click()
        page.wait_for_selector(panel)
        page.keyboard.press("Escape")
        page.wait_for_selector(panel, state="hidden")
    page.click("[data-deck=chronicle]")
    page.wait_for_selector(".chronicle-record[open] .vignette")
    page.keyboard.press("Escape")
    page.click("#fitRealms")
    page.click("[data-deck=situations]")
    for selector in ('[data-sit-section="library"]', '[data-sit-category]', '[data-sit-preset]'):
        page.locator(selector).first.click()
    page.click("#situationCreateForm button[type=submit]")
    page.wait_for_selector("[data-sit-id]")
    # A returning walker should not respawn when the monthly snapshot is rebuilt.
    walker = page.evaluate("""() => {
        const m = livingMovers.find(m => m.kind === 'civilian');
        m.t = .92;
        m.dir = -1;
        return m.id;
    }""")
    month = page.evaluate("STATE.day")
    page.click("#stepBtn")
    page.wait_for_function("month => STATE.day > month", arg=month)
    page.wait_for_selector(".responseLine")
    assert page.evaluate("""id => {
        render(true);
        const m = livingMovers.find(m => m.id === id);
        return m.t === .92 && m.dir === -1;
    }""", walker)
    page.set_viewport_size({"width": 390, "height": 844})
    page.click("[data-sit-id]")
    page.wait_for_selector(".situation-country-response")
    for size in ("peek", "full", "half"):
        page.click(f"[data-size={size}]")
        assert page.get_attribute("#situationDetail", "data-size") == size
    page.keyboard.press("Escape")
    page.click("[data-deck=world]")
    page.wait_for_function("realmOverview && realmLabels.length === Object.keys(STATE.countries).length")
    assert page.evaluate("STATE.paused && !STATE.player_country")
    check_motion(page)
    assert not errors, errors


def check_motion(page):
    # Sample closely spaced updates at 60 Hz without touching the live game state.
    frames = page.evaluate("""async () => {
        const mapMotion = createMapMotion();
        const id = 'test';
        const route = [[1,2], [2,2], [3,2], [4,2]];
        const sample = () => mapMotion.position('demo', {army_id:id}).x;
        const update = i => mapMotion.sync({countries:{demo:{armies:[{
            army_id:id, strength:1, tile:route[i], march:i===3?null:{route}
        }]}}});
        update(0);
        const frames = [sample()];
        update(2);
        frames.push(sample());
        for(let i=0;i<180 && frames.at(-1)!==cx(route[3]);i++){
            await new Promise(requestAnimationFrame);
            mapMotion.advance(1/60);
            frames.push(sample());
            if(i===3)update(3);
        }
        mapMotion.reset();
        update(0);
        if(sample() !== cx(route[0]))throw Error("stale position");
        return frames;
    }""")
    assert frames[0] == frames[1]
    assert abs(frames[-1] - 4 * 3**.5) < 1e-6
    assert all(0 <= b - a <= .551 for a, b in zip(frames, frames[1:]))
    assert page.evaluate("""() => {
        const wagon = {id:'wagon', path:[[1,2],[2,2]], t:.04, dir:-1, speed:.05};
        const changed = {...wagon, path:[[1,2],[1,3]]};
        const [m] = mapMotion.reconcile([wagon], [changed]);
        if(m.path === changed.path || m.t !== .04 || m.dir !== -1)return false;
        for(let i=0;i<10;i++)mapMotion.advanceAmbient(m, .05 * Math.sqrt(8));
        return m.path === changed.path && m.dir === 1 && m.t < .05;
    }""")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="eos-stage-") as tmp:
        live_server.SAVE_DIR = Path(tmp) / "saves"
        session = live_server.LiveSession(paused=True, load_path=ROOT / "examples/civil_networks/save.json")
        live_server.Handler.session = session
        with ThreadingHTTPServer(("127.0.0.1", 0), live_server.Handler) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                session.simulation.step_months(3)
                session.save_current("观战测试")
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(channel="msedge", headless=True)
                    check(browser.new_page(viewport={"width": 1366, "height": 768}),
                          f"http://127.0.0.1:{server.server_port}/")
                    browser.close()
            finally:
                server.shutdown()
                session.stop()

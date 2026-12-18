const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const { chromium } = require('playwright');
const root = path.resolve(__dirname, '..');
const server = http.createServer((req, res) => {
  let file = path.resolve(root, '.' + new URL(req.url, 'http://localhost').pathname);
  if (file !== root && !file.startsWith(root + path.sep)) return res.writeHead(403).end();
  if (fs.existsSync(file) && fs.statSync(file).isDirectory()) file = path.join(file, 'index.html');
  if (!fs.existsSync(file)) return res.writeHead(404).end();
  res.setHeader('Content-Type', {'.html':'text/html', '.js':'text/javascript', '.css':'text/css'}[path.extname(file)] || 'application/octet-stream');
  fs.createReadStream(file).pipe(res);
});
async function run() {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch({headless:true, ...(process.platform === 'win32' ? {channel:'msedge'} : {})});
  try {
    for (const scenario of ['slow catalogue', 'status only', 'missing relay', 'slow ranking']) {
      const page = await browser.newPage();
      if (scenario === 'status only') await page.setViewportSize({width:390, height:844});
      let relay = scenario === 'slow ranking' ? {username:'fixture', name:'Fixture DJ', platform:'TikTok'} : null;
      let statusOnly = scenario === 'status only' || scenario === 'slow catalogue';
      let catalogueCalls = 0;
      const next = {username:'queued', name:'Queued DJ', platform:'TikTok'};
      let release;
      const gate = new Promise(resolve => { release = resolve; });
      await page.addInitScript(() => {
        window.hlsFixture = {attached:0, destroyed:0, urls:[]};
        const realNow = Date.now;
        window.fixtureTimeOffset = 0;
        Date.now = () => realNow() + window.fixtureTimeOffset;
        window.Hls = class {
          static Events = {MANIFEST_PARSED:'manifest', ERROR:'error'};
          static ErrorDetails = {BUFFER_STALLED_ERROR:'stall'};
          static ErrorTypes = {NETWORK_ERROR:'network', MEDIA_ERROR:'media'};
          static isSupported() {return true;}
          loadSource(url) {window.hlsFixture.urls.push(url);}
          attachMedia(video) {
            window.hlsFixture.attached++;
            const canvas = document.createElement('canvas');
            canvas.width = canvas.height = 64;
            this.timer = setInterval(() => canvas.getContext('2d').fillRect(0,0,64,64), 40);
            video.srcObject = canvas.captureStream(25);
          }
          on(event, callback) {if(event === 'manifest') setTimeout(callback, 0);}
          destroy() {window.hlsFixture.destroyed++; clearInterval(this.timer);}
          startLoad() {}
          recoverMediaError() {}
        };
      });
      await page.route('**/*', async route => {
        const url = route.request().url();
        if (url.startsWith(base)) return route.continue();
        if (url.includes('/api/status')) {
          return route.fulfill({json:statusOnly ? {
            relay_username:'fixture', relay_platform:'TikTok', video:{healthy:true}
          } : {}});
        }
        if (url.includes('/api/live?') || url.endsWith('/api/live')) {
          if (url.includes('include_learned=true')) {
            return route.fulfill({json:{favourites:Array.from({length:5}, (_, i) => ({
              username:'offline'+i, rrr_learned_genres:['Jazz Fusion']
            }))}});
          }
          catalogueCalls++;
          if (scenario === 'slow catalogue') await gate;
          return route.fulfill({json:{relay, live:relay ? [relay, next] : [], favourites:statusOnly ? [
            {username:'fixture', platform:'Twitch', name:'Wrong DJ'},
            {username:'fixture', platform:'TikTok', name:'Station DJ', bio:'On the decks'}
          ] : []}});
        }
        if (url.includes('/api/genre-match')) {
          if (scenario === 'slow ranking') await gate;
          return route.fulfill({json:{ranked:[{...next, score:82}]}});
        }
        if (url.includes('/api/ai-genre?')) await gate;
        if (url.includes('api.radiorrr.com')) return route.fulfill({json:{}});
        return route.abort();
      });
      await page.goto(base);
      await page.waitForFunction(() => document.getElementById('liveDjVideo').currentTime > 0.2);
      let fixture = await page.evaluate(() => window.hlsFixture);
      assert.equal(fixture.attached, 1, `${scenario}: stream starts without metadata`);
      assert.equal(fixture.destroyed, 0);
      assert.match(fixture.urls[0], /^https:\/\/stream\.radiorrr\.com\/api\/live-stream\?/);
      if (scenario === 'slow ranking') {
        // Ranking and the selected DJ's detector request are both unresolved.
        await page.waitForFunction(() =>
          document.getElementById('randomLiveDjName').textContent.includes('Fixture DJ') &&
          document.querySelector('.dj-secondary-name')?.textContent === 'Queued DJ',
          null, {timeout: 5000});
        assert.equal(await page.locator('.dj-secondary-match-value').textContent(), '—');
      }
      if (scenario === 'slow catalogue') {
        await page.waitForFunction(() => document.querySelector('#randomLiveDjName').textContent.includes('fixture'), null, {timeout:2000});
      }
      if (scenario === 'status only') {
        await page.waitForFunction(() => document.querySelector('#randomLiveDjBio').textContent === 'On the decks', null, {timeout:2000});
        assert.match(await page.locator('#randomLiveDjName').textContent(), /Station DJ/);
      }
      await page.locator('#liveSoundPrompt').click({timeout:3000});
      assert.equal(await page.locator('#liveSoundPrompt').isVisible(), false);
      const before = await page.locator('#liveDjVideo').evaluate(v => v.currentTime);
      statusOnly = false;
      relay = {username:'fixture', name:'Fixture DJ', platform:'TikTok'};
      release();
      if (scenario === 'missing relay') {
        await page.waitForFunction(() => document.querySelector('#randomLiveDjName').textContent.includes('Fixture DJ'), null, {timeout:4500});
        assert.ok(catalogueCalls >= 2);
      } else await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true})));
      await page.waitForFunction(() => document.getElementById('randomLiveDjName').textContent.includes('Fixture DJ'));
      await page.waitForFunction(() =>
        document.querySelector('.dj-secondary-match-value')?.textContent === '82%');
      fixture = await page.evaluate(() => window.hlsFixture);
      assert.equal(fixture.attached, 1, 'DJ metadata must keep the shared HLS connection');
      assert.equal(fixture.destroyed, 0);
      assert.equal(await page.locator('#liveDjVideo').evaluate(v => v.muted), false);
      await page.waitForFunction(t => document.getElementById('liveDjVideo').currentTime > t, before + 0.2);
      // A station handoff updates metadata while the shared feed remains connected.
      if (scenario === 'slow ranking') {
        await page.locator('#djDiscoveryEditSound').click({timeout:4000});
        await page.locator('#djDiscoveryGenreSearch').fill('fusion');
        await page.locator('[data-add-genre="Jazz Fusion"]').click({timeout:4000});
        await page.locator('[data-remove-genre="Jazz Fusion"]').click({timeout:4000});
      }
      // Simulate the media element falling back to muted during the handoff.
      await page.locator('#liveDjVideo').evaluate(v => { v.muted = true; });
      relay = {username:'second', name:'Second DJ', platform:'YouTube'};
      await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true})));
      await page.waitForFunction(() => document.getElementById('randomLiveDjName').textContent.includes('Second DJ'));
      assert.equal(await page.evaluate(() => window.hlsFixture.attached), 1);
      assert.equal(await page.locator('#liveDjVideo').evaluate(v => v.muted), false);
      assert.equal(await page.locator('#liveDjUnmute').getAttribute('aria-pressed'), 'true');
      relay = null;
      await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true})));
      await page.waitForTimeout(250);
      await page.evaluate(() => {
        window.fixtureTimeOffset = 121000;
        window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}));
      });
      await page.waitForFunction(() => document.getElementById('randomLiveDjName').textContent === 'Radio RRR Live');
      assert.equal(await page.evaluate(() => window.hlsFixture.attached), 1);
      assert.equal(await page.evaluate(() => window.hlsFixture.destroyed), 0);
      assert.equal(await page.locator('#liveDjVideo').evaluate(v => v.muted), false);
      await page.locator('#liveDjUnmute').click();
      assert.equal(await page.locator('#liveSoundPrompt').isVisible(), false);
      await page.locator('#liveDjVideo').evaluate(v => {
        for (const type of ['canplay', 'playing']) v.dispatchEvent(new Event(type));
      });
      assert.equal(await page.locator('#liveDjVideo').evaluate(v => v.muted), true,
        'an explicit mute survives playback recovery');
      console.log(`PASS: ${scenario}; playback advances before metadata, preserves HLS and unmute across metadata, DJ handoff and expired metadata grace`);
      await page.close();
    }
  } finally {await browser.close();}
}
run().catch(error => {console.error(error); process.exitCode=1;}).finally(() => server.close());

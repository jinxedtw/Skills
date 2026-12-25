// One fresh browser profile. No personal browser, screenshots, clicks or input.
const { chromium } = require('playwright');
const [url, serial, allowed, minWidth = 0, minHeight = 0] = process.argv.slice(2);
let stage = 'browser_launch';
async function verify() {
    const options = {headless:true, args:['--no-proxy-server']};
    const browser = await chromium.launch({...options, channel:'chrome'})
        .catch(() => chromium.launch(options));
    try {
        const context = await browser.newContext({serviceWorkers:'block'});
        const page = await context.newPage();
        page.setDefaultTimeout(15000);
        stage = 'browser_source';
        const ip = await page.goto('https://api.ipify.org', {timeout:10000});
        if (!ip.ok() || ip.url() !== 'https://api.ipify.org/' ||
            (await ip.text()).trim() !== allowed) throw Error();
        const target = new URL(url);
        await context.route('**/*', route => new URL(route.request().url()).origin === target.origin
            ? route.continue() : route.abort());
        stage = 'browser_device';
        await page.goto(url);
        const href = await page.waitForFunction(serial => {
            for (const a of document.links) {
                const u = new URL(a.href);
                const q = new URLSearchParams(u.hash.slice(2));
                if (u.origin !== location.origin || u.pathname !== '/' || !u.hash.startsWith('#!') ||
                    q.get('action') !== 'stream' || q.get('udid') !== serial || q.get('player') !== 'mse') continue;
                const ws = new URL(q.get('ws'));
                if (ws.protocol === 'ws:' && ws.host === location.host && ws.searchParams.get('action') === 'proxy-adb'
                    && ws.searchParams.get('udid') === serial && !ws.username && !ws.password) return u.href;
            }
        }, serial);
        const stream = await context.newPage();
        stream.setDefaultTimeout(18000);
        let socket, frames = 0;
        stream.on('websocket', w => {
            const u = new URL(w.url());
            if (u.host === target.host && u.searchParams.get('action') === 'proxy-adb'
                && u.searchParams.get('udid') === serial) {
                socket = w;
                frames = 0;
                w.on('framereceived', () => { if (socket === w) frames++; });
            }
        });
        stage = 'browser_stream';
        await stream.goto(await href.jsonValue());
        await stream.waitForFunction(() => {
            const v = document.querySelector('video');
            return v && v.readyState >= 2 && v.videoWidth > 0 && v.videoHeight > 0 &&
                v.currentTime > 0 && !v.error && v.getVideoPlaybackQuality().totalVideoFrames > 0;
        });
        if (!socket || socket.isClosed() || frames < 2 || new URL(stream.url()).origin !== target.origin) throw Error();
        const dimensions = await stream.evaluate(() => {
            const v = document.querySelector('video');
            const r = v.getBoundingClientRect();
            const canvas = v.parentElement.querySelector('canvas');
            const t = canvas && canvas.getBoundingClientRect();
            return {width: v.videoWidth, height: v.videoHeight,
                display: {width: r.width, height: r.height, x: r.x, y: r.y},
                touch: t && {width: t.width, height: t.height, x: t.x, y: t.y}};
        });
        console.error(JSON.stringify({stream: dimensions}));
        if (dimensions.width < Number(minWidth) || dimensions.height < Number(minHeight)) {
            stage = 'browser_resolution'; throw Error();
        }
        console.log('verified');
    } finally {
        await browser.close();
    }
}
verify().catch(() => { console.log(stage); process.exitCode = 1; });

// Loaded before ws-scrcpy: encode at device resolution; fit only the CSS display.
(() => {
    const originalGet = Storage.prototype.getItem;
    const originalSet = Storage.prototype.setItem;
    Storage.prototype.getItem = function (key) {
        if (this === window.localStorage && /^MseDecoder:/.test(key)) {
            // ws-scrcpy's built-in fit also reduces encoder resolution to viewport size.
            if (key.endsWith(':fit')) return 'false';
            const marker = `remote-server:hd-v1:${key}`;
            if (!originalGet.call(this, marker)) {
                let saved = {};
                try { saved = JSON.parse(originalGet.call(this, key) || '{}') || {}; } catch (_) {}
                Object.assign(saved, {bitrate: 8000000, maxFps: 30, iFrameInterval: 2,
                    bounds: {width: 1080, height: 2400}, lockedVideoOrientation: -1});
                originalSet.call(this, key, JSON.stringify(saved));
                originalSet.call(this, marker, '1');
            }
        }
        return originalGet.call(this, key);
    };
    function mseHash(hash) {
        if (!hash.startsWith('#!')) return hash;
        const q = new URLSearchParams(hash.slice(2));
        if (q.get('action') === 'stream') q.set('player', 'mse');
        return '#!' + q.toString();
    }
    const hash = mseHash(location.hash);
    if (hash !== location.hash) location.replace(hash);
    function fit() {
        document.querySelectorAll('a[href*="action=stream"]').forEach(a => {
            const u = new URL(a.href); u.hash = mseHash(u.hash);
            if (a.href !== u.href) a.href = u.href;
        });
        document.querySelectorAll('video.video-layer').forEach(video => {
            if (!video.videoWidth || !video.videoHeight) return;
            const controls = video.closest('.device-view')?.querySelector('.control-buttons-list');
            const toolbar = controls?.getBoundingClientRect().width || 52;
            const scale = Math.min((innerWidth - toolbar - 24) / video.videoWidth,
                (innerHeight - 24) / video.videoHeight);
            const width = Math.round(video.videoWidth * scale) + 'px';
            const height = Math.round(video.videoHeight * scale) + 'px';
            const parent = video.parentElement;
            if (!parent) return;
            const set = (el, key, val) => {
                if (el.style.getPropertyValue(key) !== val) el.style.setProperty(key, val);
            };
            set(parent, 'position', 'relative'); set(parent, 'width', width);
            set(parent, 'height', height); set(parent, 'margin', '12px auto');
            parent.querySelectorAll('video, canvas, .touch-layer').forEach(el => {
                set(el, 'width', width); set(el, 'height', height);
            });
        });
    }
    addEventListener('DOMContentLoaded', () => {
        const style = document.createElement('style');
        style.textContent = `
body.stream > .device-view {position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);float:none;display:flex;flex-direction:row-reverse;align-items:flex-start;}
body.stream .device-view > .video {position:relative;float:none;flex:none;}
body.stream .video-layer,body.stream .touch-layer {left:0;top:0;}
body.stream .control-buttons-list {float:none;flex:none;}`;
        document.head.appendChild(style);
        let queued = false;
        new MutationObserver(() => {
            if (queued) return;
            queued = true; requestAnimationFrame(() => { queued = false; fit(); });
        }).observe(document.body, {childList: true, subtree: true, attributes: true,
            attributeFilter: ['href', 'width', 'height', 'style']});
        fit();
    });
    addEventListener('resize', fit);
    addEventListener('loadedmetadata', fit, true);
})();

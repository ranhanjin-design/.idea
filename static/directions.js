// Shared by the Leaflet detail card, Agent results, and inline route replies.
(function () {
    const modes = {walking: '步行', driving: '驾车', transit: '公共交通'};

    function mapsUrl(destination, origin, mode) {
        if (!destination || !Object.hasOwn(modes, mode)) return null;
        const url = new URL('https://www.google.com/maps/dir/');
        url.searchParams.set('api', '1');
        url.searchParams.set('destination', destination);
        if (origin.trim()) url.searchParams.set('origin', origin.trim());
        url.searchParams.set('travelmode', mode);
        return url.href.length <= 2048 ? url.href : null;
    }

    function panel(route) {
        const box = document.createElement('section');
        box.className = 'pp-route';
        box.dataset.placeId = route.place_id;
        box.innerHTML = `
            <strong class="pp-name"></strong>
            <p class="pp-address"></p>
            <p class="pp-precision"></p>
            <label>出发地
                <input class="pp-origin" type="text" autocomplete="off" placeholder="留空使用当前位置，或输入起点">
            </label>
            <button type="button" class="pp-current">使用当前位置</button>
            <p class="pp-help">留空时由 Google 地图获取位置。无法定位时，可在地图中填写起点。</p>
            <label>出行方式
                <select class="pp-mode">
                    <option value="walking">步行</option>
                    <option value="driving">驾车</option>
                    <option value="transit">公共交通</option>
                </select>
            </label>
            <p class="pp-notice"></p>
            <p class="pp-error" role="alert"></p>
            <a class="pp-go" target="_blank" rel="noopener noreferrer">Get Directions ↗</a>`;
        const get = selector => box.querySelector(selector);
        get('.pp-name').textContent = route.name;
        get('.pp-address').textContent = route.address;
        if (!route.destination) {
            box.replaceChildren(get('.pp-name'), '缺少可靠坐标和地址，暂时不能导航。');
            return box;
        }
        const notes = {
            building: '导航至' + route.building + '，抵达后请按地址查找楼层及铺号。',
            address: '按分店地址搜索，出发前请核对 Google 地图匹配的位置。',
            stored_location: '使用已收录的地点坐标，请核对实际入口。'
        };
        get('.pp-precision').textContent = notes[route.precision];
        const origin = get('.pp-origin');
        const mode = get('.pp-mode');
        const link = get('.pp-go');
        origin.value = route.origin || '';
        mode.value = route.travel_mode;
        get('.pp-notice').textContent = route.notice;
        function update() {
            const url = mapsUrl(route.destination, origin.value, mode.value);
            get('.pp-current').hidden = !origin.value.trim();
            get('.pp-notice').classList.toggle('pp-transit', mode.value === 'transit');
            get('.pp-error').textContent = url ? '' : '路线链接过长，请缩短起点地址。';
            if (url) link.href = url;
            else link.removeAttribute('href');
        }
        get('.pp-current').onclick = () => {
            origin.value = '';
            update();
            origin.focus();
        };
        origin.oninput = update;
        mode.onchange = update;
        origin.onkeydown = event => {
            if (!event.isComposing && event.key === 'Enter' && link.hasAttribute('href')) link.click();
        };
        update();
        return box;
    }

    async function open(placeId) {
        const dialog = document.createElement('dialog');
        dialog.className = 'pp-dialog';
        dialog.setAttribute('aria-label', '前往目的地');
        dialog.innerHTML = `<header>路线导航<button type="button" aria-label="关闭导航">×</button></header>
            <div class="pp-body" aria-live="polite">正在核对目的地…</div>`;
        const body = dialog.querySelector('.pp-body');
        dialog.querySelector('button').onclick = () => dialog.close();
        dialog.onclose = () => dialog.remove();
        document.body.appendChild(dialog);
        dialog.showModal();
        try {
            const res = await fetch('/api/locations/' + encodeURIComponent(placeId) + '/directions');
            if (res.status === 404) {
                body.textContent = '地点已失效，请重新选择。';
                return;
            }
            if (!res.ok) throw new Error('directions unavailable');
            const route = await res.json();
            if (dialog.open) body.replaceChildren(panel(route));
        } catch (_) {
            body.textContent = '暂时无法读取路线，请检查网络后重试。';
        }
    }

    document.addEventListener('click', event => {
        const button = event.target.closest('button[data-directions-id]');
        if (button) open(decodeURIComponent(button.dataset.directionsId));
    });
    window.PawDirections = {open, panel, mapsUrl};
})();

const state = window.captionCutCropState;
const video = state?.video;

if (!state || !video) {
  throw new Error('视频打码界面尚未就绪。');
}

const preview = video.closest('.preview');
const overlay = document.createElement('div');
overlay.className = 'region-blur-overlay';
overlay.setAttribute('aria-label', '视频打码区域');
preview.append(overlay);

const workspace = document.createElement('section');
workspace.className = 'region-blur-workspace';
workspace.setAttribute('aria-labelledby', 'regionBlurHeading');
workspace.innerHTML = `
  <div class="region-blur-heading">
    <div>
      <h3 id="regionBlurHeading">局部打码</h3>
      <p>在上方画面拖动框选区域，可拖动框体调整位置或拖动角点调整大小。</p>
    </div>
    <button id="regionBlurAdd" type="button" disabled>新增打码框</button>
  </div>
  <p class="region-blur-notice">打码框固定在画面位置，不会跟踪移动目标。请逐段检查目标移动后的画面。</p>
  <div id="regionBlurList" class="region-blur-list"><p class="region-blur-empty">导入视频后新增一个区域，最多支持 5 个。</p></div>
  <div class="region-blur-preview-controls">
    <label>预览时间（秒）<input id="regionBlurTime" type="number" min="0" step="0.01" value="0" disabled></label>
    <button id="regionBlurPreview" type="button" disabled>生成打码预览帧</button>
    <button id="regionBlurExport" type="button" class="primary" disabled>导出打码视频</button>
    <span id="regionBlurStatus" role="status" aria-live="polite"></span>
  </div>
  <div class="region-blur-result" hidden>
    <img id="regionBlurResult" alt="所选时间点实际打码效果预览">
  </div>`;
preview.after(workspace);

const addButton = workspace.querySelector('#regionBlurAdd');
const list = workspace.querySelector('#regionBlurList');
const timeInput = workspace.querySelector('#regionBlurTime');
const previewButton = workspace.querySelector('#regionBlurPreview');
const exportButton = workspace.querySelector('#regionBlurExport');
const status = workspace.querySelector('#regionBlurStatus');
const resultBox = workspace.querySelector('.region-blur-result');
const resultImage = workspace.querySelector('#regionBlurResult');

const maxRegions = 5;
const minSide = 0.015;
let regions = [];
let selectedId = null;
let drawing = false;
let pointerAction = null;
let operation = 0;

function makeId() {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function clamp(value, low, high) {
  return Math.max(low, Math.min(high, value));
}

function videoContentBounds() {
  const box = video.getBoundingClientRect();
  if (!video.videoWidth || !video.videoHeight || !box.width || !box.height) return box;
  const scale = Math.min(box.width / video.videoWidth, box.height / video.videoHeight);
  const width = video.videoWidth * scale;
  const height = video.videoHeight * scale;
  return {
    left: box.left + (box.width - width) / 2,
    top: box.top + (box.height - height) / 2,
    width,
    height
  };
}

function sourcePoint(event) {
  const bounds = videoContentBounds();
  return {
    x: clamp((event.clientX - bounds.left) / bounds.width, 0, 1),
    y: clamp((event.clientY - bounds.top) / bounds.height, 0, 1)
  };
}

function selectedRegion() {
  return regions.find(region => region.id === selectedId);
}

function updateOverlay() {
  const bounds = videoContentBounds();
  const previewBounds = preview.getBoundingClientRect();
  overlay.style.left = `${bounds.left - previewBounds.left}px`;
  overlay.style.top = `${bounds.top - previewBounds.top}px`;
  overlay.style.width = `${bounds.width}px`;
  overlay.style.height = `${bounds.height}px`;
  overlay.replaceChildren();
  regions.forEach((region, index) => {
    const box = document.createElement('div');
    const active = video.currentTime >= region.start && video.currentTime <= region.end;
    box.className = `region-blur-box${region.id === selectedId ? ' is-selected' : ''}${active ? '' : ' is-outside-time'}`;
    box.style.left = `${region.x * 100}%`;
    box.style.top = `${region.y * 100}%`;
    box.style.width = `${region.width * 100}%`;
    box.style.height = `${region.height * 100}%`;
    box.dataset.regionId = region.id;
    box.setAttribute('role', 'button');
    box.setAttribute('aria-label', `打码区域 ${index + 1}，拖动调整位置`);
    const badge = document.createElement('span');
    badge.textContent = `区域 ${index + 1}`;
    box.append(badge);
    if (region.id === selectedId) {
      for (const corner of ['nw', 'ne', 'sw', 'se']) {
        const handle = document.createElement('i');
        handle.className = `region-blur-handle handle-${corner}`;
        handle.dataset.resize = corner;
        handle.setAttribute('aria-hidden', 'true');
        box.append(handle);
      }
    }
    box.addEventListener('pointerdown', event => startMove(event, region));
    box.addEventListener('click', event => {
      event.stopPropagation();
      if (selectedId !== region.id) {
        selectedId = region.id;
        render();
      }
    });
    overlay.append(box);
  });
  overlay.classList.toggle('is-drawing', drawing);
  if (document.activeElement !== timeInput && Number.isFinite(video.currentTime)) {
    timeInput.value = video.currentTime.toFixed(2);
  }
}

function updateButtons() {
  const ready = Boolean(state.videoName && video.videoWidth && video.videoHeight);
  addButton.disabled = !ready || (regions.length >= maxRegions && !drawing);
  previewButton.disabled = !ready || regions.length === 0 || Boolean(pointerAction);
  exportButton.disabled = !ready || regions.length === 0 || Boolean(pointerAction);
  timeInput.disabled = !ready;
  if (!ready) {
    addButton.textContent = '新增打码框';
    drawing = false;
    overlay.classList.remove('is-drawing');
  } else if (drawing) {
    addButton.textContent = '拖动画框…（取消）';
  } else {
    addButton.textContent = '新增打码框';
  }
  overlay.classList.toggle('is-drawing', drawing);
}

function render() {
  if (!regions.length) {
    list.innerHTML = '<p class="region-blur-empty">导入视频后新增一个区域，最多支持 5 个。</p>';
  } else {
    list.replaceChildren();
    regions.forEach((region, index) => {
      const card = document.createElement('article');
      card.className = `region-blur-card${region.id === selectedId ? ' is-selected' : ''}`;
      card.dataset.regionId = region.id;
      const heading = document.createElement('div');
      heading.className = 'region-blur-card-heading';
      const title = document.createElement('strong');
      title.textContent = `区域 ${index + 1}`;
      const dimensions = document.createElement('span');
      dimensions.textContent = `${Math.round(region.width * 100)}% × ${Math.round(region.height * 100)}%`;
      heading.append(title, dimensions);

      const fields = document.createElement('div');
      fields.className = 'region-blur-fields';
      const startField = numberField('开始（秒）', region.start, 0, video.duration || 0, 'start');
      const endField = numberField('结束（秒）', region.end, 0, video.duration || 0, 'end');
      const strength = document.createElement('label');
      strength.className = 'region-blur-strength';
      strength.innerHTML = '<span>模糊强度</span>';
      const range = document.createElement('input');
      range.type = 'range';
      range.min = '4';
      range.max = '30';
      range.step = '1';
      range.value = String(region.strength);
      range.setAttribute('aria-label', `区域 ${index + 1} 模糊强度`);
      const strengthValue = document.createElement('output');
      strengthValue.textContent = String(region.strength);
      range.addEventListener('input', () => {
        region.strength = Number(range.value);
        strengthValue.textContent = range.value;
      });
      strength.append(range, strengthValue);
      fields.append(startField, endField, strength);

      const actions = document.createElement('div');
      actions.className = 'region-blur-card-actions';
      const setStart = document.createElement('button');
      setStart.type = 'button';
      setStart.textContent = '起点设为播放位置';
      setStart.addEventListener('click', () => setBoundary(region, 'start'));
      const setEnd = document.createElement('button');
      setEnd.type = 'button';
      setEnd.textContent = '终点设为播放位置';
      setEnd.addEventListener('click', () => setBoundary(region, 'end'));
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'region-blur-delete';
      remove.textContent = '删除';
      remove.addEventListener('click', () => {
        regions = regions.filter(item => item.id !== region.id);
        if (selectedId === region.id) selectedId = regions[0]?.id ?? null;
        render();
      });
      actions.append(setStart, setEnd, remove);
      card.append(heading, fields, actions);
      card.addEventListener('click', event => {
        if (event.target.closest('button,input')) return;
        if (selectedId !== region.id) {
          selectedId = region.id;
          render();
        }
      });
      list.append(card);
    });
  }
  updateOverlay();
  updateButtons();
}

function numberField(labelText, value, min, max, key) {
  const label = document.createElement('label');
  label.textContent = labelText;
  const input = document.createElement('input');
  input.type = 'number';
  input.min = String(min);
  input.max = String(max);
  input.step = '0.01';
  input.value = Number(value).toFixed(2);
  input.dataset.field = key;
  input.addEventListener('change', () => {
    const region = regions.find(item => item.id === input.closest('.region-blur-card')?.dataset.regionId);
    if (!region) return;
    const end = Number(input.value);
    if (!Number.isFinite(end) || end < 0 || end > video.duration) {
      input.value = Number(region[key]).toFixed(2);
      return;
    }
    const minimumDuration = 0.01;
    region[key] = clamp(end, key === 'start' ? 0 : minimumDuration,
      key === 'start' ? Math.max(0, video.duration - minimumDuration) : video.duration);
    if (region.end <= region.start) {
      if (key === 'start') region.end = Math.min(video.duration, region.start + minimumDuration);
      else region.start = Math.max(0, region.end - minimumDuration);
    }
    render();
  });
  label.append(input);
  return label;
}

function setBoundary(region, key) {
  const minimumDuration = 0.01;
  const point = clamp(video.currentTime, 0, video.duration);
  let appliedPoint = point;
  if (key === 'start') {
    appliedPoint = Math.min(point, Math.max(0, video.duration - minimumDuration));
    region.start = appliedPoint;
    if (region.end <= appliedPoint) region.end = Math.min(video.duration, appliedPoint + minimumDuration);
  } else {
    appliedPoint = Math.max(point, minimumDuration);
    region.end = appliedPoint;
    if (region.start >= appliedPoint) region.start = Math.max(0, appliedPoint - minimumDuration);
  }
  video.currentTime = appliedPoint;
  timeInput.value = appliedPoint.toFixed(2);
  render();
}

function startMove(event, region) {
  event.preventDefault();
  event.stopPropagation();
  selectedId = region.id;
  const point = sourcePoint(event);
  const corner = event.target.dataset.resize;
  pointerAction = {
    type: corner ? 'resize' : 'move',
    corner,
    region,
    origin: { x: point.x, y: point.y },
    initial: { x: region.x, y: region.y, width: region.width, height: region.height }
  };
  updateButtons();
}

function movePointer(event) {
  if (!pointerAction || !['move', 'resize'].includes(pointerAction.type)) return;
  const point = sourcePoint(event);
  const dx = point.x - pointerAction.origin.x;
  const dy = point.y - pointerAction.origin.y;
  const { region, initial, corner, type } = pointerAction;
  if (type === 'move') {
    region.x = clamp(initial.x + dx, 0, 1 - initial.width);
    region.y = clamp(initial.y + dy, 0, 1 - initial.height);
  } else {
    const west = corner.includes('w');
    const north = corner.includes('n');
    const right = initial.x + initial.width;
    const bottom = initial.y + initial.height;
    if (west) {
      const x = clamp(initial.x + dx, 0, right - minSide);
      region.x = x;
      region.width = right - x;
    } else {
      region.width = clamp(initial.width + dx, minSide, 1 - initial.x);
    }
    if (north) {
      const y = clamp(initial.y + dy, 0, bottom - minSide);
      region.y = y;
      region.height = bottom - y;
    } else {
      region.height = clamp(initial.height + dy, minSide, 1 - initial.y);
    }
  }
  updateOverlay();
}

function stopPointer() {
  if (!pointerAction) return;
  pointerAction = null;
  updateOverlay();
  updateButtons();
  render();
}

function beginDrawing(event) {
  if (!drawing || event.target !== overlay) return;
  event.preventDefault();
  const point = sourcePoint(event);
  pointerAction = { type: 'draw', origin: point, current: point };
  overlay.setPointerCapture(event.pointerId);
  updateButtons();
  updateOverlay();
}

function finishDrawing() {
  if (!pointerAction || pointerAction.type !== 'draw') return;
  const { origin, current } = pointerAction;
  const x = Math.min(origin.x, current.x);
  const y = Math.min(origin.y, current.y);
  const width = Math.abs(origin.x - current.x);
  const height = Math.abs(origin.y - current.y);
  pointerAction = null;
  drawing = false;
  if (width >= minSide && height >= minSide) {
    const end = Number.isFinite(video.duration) ? video.duration : 60;
    const region = {
      id: makeId(), x, y, width, height,
      start: 0, end,
      strength: 12
    };
    regions.push(region);
    selectedId = region.id;
    status.textContent = '已新增区域，可调整时间范围和模糊强度。';
  } else {
    status.textContent = '框选区域太小，请重新拖动画框。';
  }
  render();
}

function toPixels() {
  return regions.map(region => {
    const x = clamp(Math.round(region.x * video.videoWidth), 0, video.videoWidth - 2);
    const y = clamp(Math.round(region.y * video.videoHeight), 0, video.videoHeight - 2);
    const right = clamp(Math.round((region.x + region.width) * video.videoWidth), x + 2, video.videoWidth);
    const bottom = clamp(Math.round((region.y + region.height) * video.videoHeight), y + 2, video.videoHeight);
    return {
      x,
      y,
      width: right - x,
      height: bottom - y,
      start: Number(region.start),
      end: Number(region.end),
      strength: Number(region.strength)
    };
  });
}

async function previewFrame() {
  if (!regions.length || !state.videoName) return;
  const timestamp = Number(timeInput.value);
  if (!Number.isFinite(timestamp) || timestamp < 0 || timestamp >= video.duration) {
    status.textContent = '预览时间须大于等于 0，并早于视频结束时间。';
    return;
  }
  const requestId = ++operation;
  previewButton.disabled = true;
  status.textContent = '正在生成实际打码预览帧…';
  try {
    const result = await state.request('/api/region-blur/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ video: state.videoName, timestamp, regions: toPixels() })
    });
    if (requestId !== operation) return;
    resultImage.src = `${result.url}${result.url.includes('?') ? '&' : '?'}t=${Date.now()}`;
    resultImage.alt = `${timestamp.toFixed(2)} 秒实际打码预览`;
    resultBox.hidden = false;
    status.textContent = `已生成 ${timestamp.toFixed(2)} 秒的打码预览帧。`;
  } catch (error) {
    if (requestId === operation) status.textContent = error.message;
  } finally {
    if (requestId === operation) updateButtons();
  }
}

async function exportBlurredVideo() {
  if (!regions.length || !state.videoName) return;
  const requestId = ++operation;
  exportButton.disabled = true;
  status.textContent = '正在使用 FFmpeg 导出打码视频…';
  try {
    const result = await state.request('/api/region-blur/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ video: state.videoName, regions: toPixels() })
    });
    if (requestId !== operation) return;
    state.download(result.url);
    status.textContent = `打码视频已导出：${result.name}`;
  } catch (error) {
    if (requestId === operation) status.textContent = error.message;
  } finally {
    if (requestId === operation) updateButtons();
  }
}

addButton.addEventListener('click', () => {
  if (regions.length >= maxRegions && !drawing) return;
  drawing = !drawing;
  status.textContent = drawing ? '请在视频画面上按住并拖动，框出要打码的区域。' : '已取消框选。';
  updateButtons();
});
overlay.addEventListener('pointerdown', beginDrawing);
overlay.addEventListener('pointermove', event => {
  if (pointerAction?.type !== 'draw') return;
  pointerAction.current = sourcePoint(event);
  const { origin, current } = pointerAction;
  let temporary = overlay.querySelector('.region-blur-draft');
  if (!temporary) {
    temporary = document.createElement('div');
    temporary.className = 'region-blur-box region-blur-draft';
    overlay.append(temporary);
  }
  temporary.style.left = `${Math.min(origin.x, current.x) * 100}%`;
  temporary.style.top = `${Math.min(origin.y, current.y) * 100}%`;
  temporary.style.width = `${Math.abs(origin.x - current.x) * 100}%`;
  temporary.style.height = `${Math.abs(origin.y - current.y) * 100}%`;
});
overlay.addEventListener('pointerup', finishDrawing);
overlay.addEventListener('pointercancel', finishDrawing);
window.addEventListener('pointermove', movePointer);
window.addEventListener('pointerup', stopPointer);
window.addEventListener('pointercancel', stopPointer);
previewButton.addEventListener('click', previewFrame);
exportButton.addEventListener('click', exportBlurredVideo);
timeInput.addEventListener('change', () => {
  const point = Number(timeInput.value);
  if (Number.isFinite(point) && point >= 0 && point < video.duration) video.currentTime = point;
});
video.addEventListener('timeupdate', updateOverlay);
video.addEventListener('seeked', updateOverlay);
video.addEventListener('loadedmetadata', () => {
  timeInput.max = String(Math.max(0, video.duration - 0.01));
  timeInput.value = video.currentTime.toFixed(2);
  render();
});
video.addEventListener('loadeddata', () => {
  if (Number.isFinite(video.currentTime)) timeInput.value = video.currentTime.toFixed(2);
});
window.addEventListener('captioncut:video-changed', () => {
  operation += 1;
  regions = [];
  selectedId = null;
  drawing = false;
  pointerAction = null;
  resultImage.removeAttribute('src');
  resultBox.hidden = true;
  status.textContent = '';
  timeInput.value = '0';
  render();
});
window.addEventListener('resize', updateOverlay);

render();

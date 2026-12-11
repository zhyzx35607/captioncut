const state = window.captionCutCropState;
const video = state.video;
const cropVideo = document.querySelector('#cropVideo');
const backgroundVideo = document.querySelector('#cropBackgroundVideo');
const cropFrame = document.querySelector('#cropFrame');
const ratioSelect = document.querySelector('#cropRatio');
const modeSelect = document.querySelector('#cropMode');
const horizontal = document.querySelector('#cropHorizontal');
const vertical = document.querySelector('#cropVertical');
const horizontalValue = document.querySelector('#cropHorizontalValue');
const verticalValue = document.querySelector('#cropVerticalValue');
const resolution = document.querySelector('#cropResolution');
const finalViewport = document.querySelector('#cropFinalViewport');
const cropCaption = document.querySelector('#cropCaption');
const cropHint = document.querySelector('#cropHint');
const exportButton = document.querySelector('#cropExport');

const ratioValues = { '9:16': [9, 16], '1:1': [1, 1] };
let geometry = null;
let dragStart = null;
let infoRequest = 0;
let analysisRequest = 0;
let trajectoryPoints = null;
let trajectoryVideoName = null;
let analyzingVideoName = null;

function autoFollow() {
  return modeSelect.value === 'auto';
}

function hasUnconfirmedRetime() {
  return window.captioncutEditor?.hasPendingRetime?.() === true;
}

function updateExportAvailability() {
  exportButton.disabled = hasUnconfirmedRetime() || !state.videoName || (autoFollow() && !trajectoryPoints);
}

function ratio() {
  if (ratioSelect.value === 'original' && video.videoWidth && video.videoHeight) {
    return video.videoWidth / video.videoHeight;
  }
  const [width, height] = ratioValues[ratioSelect.value] || ratioValues['9:16'];
  return width / height;
}

function position() {
  return {
    horizontal: Number(horizontal.value),
    vertical: Number(vertical.value)
  };
}

function roundTiesToEven(value) {
  const lower = Math.floor(value);
  const fraction = value - lower;
  if (fraction < 0.5) return lower;
  if (fraction > 0.5) return lower + 1;
  return lower % 2 === 0 ? lower : lower + 1;
}

function evenOffset(available, percentage) {
  const rounded = roundTiesToEven(available * percentage / 100);
  return rounded - rounded % 2;
}

function calculateGeometry() {
  const sourceWidth = video.videoWidth;
  const sourceHeight = video.videoHeight;
  if (!sourceWidth || !sourceHeight) return null;
  let cropWidth = sourceWidth;
  let cropHeight = sourceHeight;
  if (ratioSelect.value !== 'original') {
    const [numerator, denominator] = ratioValues[ratioSelect.value];
    let scale = Math.floor(Math.min(sourceWidth / numerator, sourceHeight / denominator));
    scale -= scale % (numerator % 2 || denominator % 2 ? 2 : 1);
    if (!scale) return null;
    cropWidth = numerator * scale;
    cropHeight = denominator * scale;
  }
  const { horizontal: xPercent, vertical: yPercent } = position();
  return {
    x: evenOffset(sourceWidth - cropWidth, xPercent),
    y: evenOffset(sourceHeight - cropHeight, yPercent),
    sourceWidth,
    sourceHeight,
    cropWidth,
    cropHeight
  };
}

function subjectPositionAt(time) {
  if (!trajectoryPoints?.length) return null;
  if (time <= trajectoryPoints[0].time) return trajectoryPoints[0];
  const lastPoint = trajectoryPoints[trajectoryPoints.length - 1];
  if (time >= lastPoint.time) return lastPoint;

  let lower = 0;
  let upper = trajectoryPoints.length - 1;
  while (upper - lower > 1) {
    const middle = Math.floor((lower + upper) / 2);
    if (trajectoryPoints[middle].time <= time) lower = middle;
    else upper = middle;
  }
  const firstPoint = trajectoryPoints[lower];
  const secondPoint = trajectoryPoints[upper];
  const amount = (time - firstPoint.time) / (secondPoint.time - firstPoint.time);
  return {
    x: firstPoint.x + (secondPoint.x - firstPoint.x) * amount,
    y: firstPoint.y + (secondPoint.y - firstPoint.y) * amount
  };
}

function trackedOffset(available, sourceSize, cropSize, center) {
  if (!available) return 0;
  const requested = center * sourceSize - cropSize / 2;
  const clamped = Math.max(0, Math.min(available, requested));
  return Math.floor(clamped / 2) * 2;
}

function geometryAt(time = video.currentTime) {
  const current = calculateGeometry();
  const subject = autoFollow() && modeSelect.value !== 'blur'
    ? subjectPositionAt(time)
    : null;
  if (!current || !subject) return current;
  return {
    ...current,
    x: trackedOffset(current.sourceWidth - current.cropWidth, current.sourceWidth, current.cropWidth, subject.x),
    y: trackedOffset(current.sourceHeight - current.cropHeight, current.sourceHeight, current.cropHeight, subject.y)
  };
}

function wrapCaption(text, width, fontSize) {
  const capacity = width * 0.9 / fontSize;
  return text.replaceAll('\r\n', '\n').replaceAll('\r', '\n').split('\n').map(paragraph => {
    let line = '';
    let lineWidth = 0;
    const lines = [];
    for (const character of paragraph) {
      const characterWidth = character.codePointAt(0) <= 255 ? 0.6 : 1;
      if (line && lineWidth + characterWidth > capacity) {
        lines.push(line);
        line = '';
        lineWidth = 0;
      }
      line += character;
      lineWidth += characterWidth;
    }
    lines.push(line);
    return lines.join('\n');
  }).join('\n');
}

function updateFrame() {
  geometry = geometryAt();
  if (!geometry) return;
  const { horizontal: x, vertical: y } = position();
  const horizontalSpace = geometry.sourceWidth - geometry.cropWidth;
  const verticalSpace = geometry.sourceHeight - geometry.cropHeight;
  const blurMode = modeSelect.value === 'blur';
  const following = autoFollow();

  cropFrame.style.left = `${geometry.x / geometry.sourceWidth * 100}%`;
  cropFrame.style.top = `${geometry.y / geometry.sourceHeight * 100}%`;
  cropFrame.style.width = `${geometry.cropWidth / geometry.sourceWidth * 100}%`;
  cropFrame.style.height = `${geometry.cropHeight / geometry.sourceHeight * 100}%`;
  cropFrame.hidden = blurMode;
  cropFrame.style.pointerEvents = following ? 'none' : 'auto';
  cropFrame.querySelector('span').textContent = following ? '自动跟随主体' : '拖动调整取景';
  horizontal.disabled = blurMode || following || horizontalSpace === 0;
  vertical.disabled = blurMode || following || verticalSpace === 0;
  horizontalValue.value = following ? '自动' : `${x}%`;
  verticalValue.value = following ? '自动' : `${y}%`;
  horizontalValue.textContent = following ? '自动' : `${x}%`;
  verticalValue.textContent = following ? '自动' : `${y}%`;

  finalViewport.style.setProperty('--crop-ratio', String(ratio()));
  finalViewport.classList.toggle('blur-mode', blurMode);
  finalViewport.classList.toggle('crop-mode', !blurMode);
  backgroundVideo.style.filter = `blur(${20 * finalViewport.clientHeight / geometry.cropHeight}px)`;
  cropVideo.style.right = 'auto';
  cropVideo.style.bottom = 'auto';
  if (blurMode) {
    cropVideo.style.left = '0';
    cropVideo.style.top = '0';
    cropVideo.style.width = '100%';
    cropVideo.style.height = '100%';
    cropVideo.style.objectFit = 'contain';
    cropVideo.style.objectPosition = '50% 50%';
  } else {
    cropVideo.style.left = `${-geometry.x / geometry.cropWidth * 100}%`;
    cropVideo.style.top = `${-geometry.y / geometry.cropHeight * 100}%`;
    cropVideo.style.width = `${geometry.sourceWidth / geometry.cropWidth * 100}%`;
    cropVideo.style.height = `${geometry.sourceHeight / geometry.cropHeight * 100}%`;
    cropVideo.style.objectFit = 'fill';
    cropVideo.style.objectPosition = '0 0';
  }
  updateResolution();
  updateCaption();
}

function updateResolution() {
  if (!geometry) {
    resolution.textContent = '读取视频尺寸后显示导出分辨率。';
    return;
  }
  resolution.textContent = `导出分辨率 ${geometry.cropWidth} × ${geometry.cropHeight} 像素`;
}

function updateCaption() {
  if (!geometry) return;
  const style = state.subtitleStyle();
  const scale = finalViewport.clientHeight / geometry.cropHeight;
  cropCaption.textContent = wrapCaption(
    state.subtitleCaption(), geometry.cropWidth, Number(style.font_size)
  );
  cropCaption.style.fontFamily = `"${style.font_family.replaceAll('"', '')}", sans-serif`;
  cropCaption.style.fontSize = `${style.font_size * scale}px`;
  cropCaption.style.left = `${style.position_x}%`;
  cropCaption.style.top = `${style.position_y}%`;
  cropCaption.style.color = style.color;
  cropCaption.style.webkitTextStroke = `${style.outline_width * scale}px ${style.outline_color}`;
  cropCaption.style.backgroundColor = style.background_opacity
    ? `color-mix(in srgb, ${style.background_color} ${style.background_opacity}%, transparent)`
    : 'transparent';
  cropCaption.style.padding = style.background_opacity ? `${4 * scale}px ${10 * scale}px` : '0';
}

async function loadOutputSize() {
  if (!state.videoName || !video.videoWidth || !video.videoHeight) return;
  const requestId = ++infoRequest;
  try {
    const result = await state.request('/api/reframe/info', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ video: state.videoName, aspect_ratio: ratioSelect.value })
    });
    if (requestId !== infoRequest) return;
    geometry = {
      ...geometry,
      sourceWidth: Number(result.source_width),
      sourceHeight: Number(result.source_height),
      cropWidth: Number(result.output_width),
      cropHeight: Number(result.output_height)
    };
    updateResolution();
    updateCaption();
  } catch {
    if (requestId === infoRequest) updateResolution();
  }
}

async function analyzeSubject() {
  if (!autoFollow() || !state.videoName || !video.videoWidth) return;
  if (trajectoryVideoName === state.videoName && trajectoryPoints?.length) {
    cropHint.textContent = `已生成 ${trajectoryPoints.length} 个跟随位置，播放预览可查看取景效果。`;
    updateExportAvailability();
    updateFrame();
    return;
  }
  if (analyzingVideoName === state.videoName) return;

  const requestedVideo = state.videoName;
  const requestId = ++analysisRequest;
  analyzingVideoName = requestedVideo;
  trajectoryPoints = null;
  updateExportAvailability();
  cropHint.textContent = '正在分析画面主体位置，请稍候…';
  try {
    const result = await state.request('/api/reframe/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ video: requestedVideo, aspect_ratio: ratioSelect.value })
    });
    if (requestId !== analysisRequest || state.videoName !== requestedVideo || !autoFollow()) return;
    const points = Array.isArray(result.points)
      ? result.points.map(point => ({ time: Number(point.time), x: Number(point.x), y: Number(point.y) }))
      : [];
    if (!points.length || points.some((point, index) => (
      !Number.isFinite(point.time) || !Number.isFinite(point.x) || !Number.isFinite(point.y)
      || point.time < 0 || point.x < 0 || point.x > 1 || point.y < 0 || point.y > 1
      || (index > 0 && point.time <= points[index - 1].time)
    ))) {
      throw new Error('主体跟随轨迹格式无效。');
    }
    trajectoryPoints = points;
    trajectoryVideoName = requestedVideo;
    cropHint.textContent = `已生成 ${points.length} 个跟随位置，播放预览可查看取景效果。`;
    updateFrame();
  } catch (error) {
    if (requestId === analysisRequest && state.videoName === requestedVideo && autoFollow()) {
      cropHint.textContent = `主体分析失败：${error.message}`;
    }
  } finally {
    if (requestId === analysisRequest) {
      analyzingVideoName = null;
      updateExportAvailability();
    }
  }
}

function updateMode() {
  updateFrame();
  if (autoFollow()) {
    analyzeSubject();
  } else {
    analysisRequest += 1;
    analyzingVideoName = null;
    cropHint.textContent = '拖动取景框调整构图，成片预览同步更新。导出会生成新文件，原视频保持不变。';
    updateExportAvailability();
  }
  document.dispatchEvent(new Event('captioncut-reframe-change'));
}

function attachPreviewVideos() {
  if (!video.currentSrc) return;
  for (const preview of [backgroundVideo, cropVideo]) {
    if (preview.src !== video.currentSrc) {
      preview.src = video.currentSrc;
      preview.load();
    }
  }
  syncPreviewVideos();
}

backgroundVideo.addEventListener('loadedmetadata', syncPreviewVideos);
cropVideo.addEventListener('loadedmetadata', syncPreviewVideos);

function syncPreviewVideos() {
  for (const preview of [backgroundVideo, cropVideo]) {
    if (preview.readyState < 1) continue;
    if (Math.abs(preview.currentTime - video.currentTime) > 0.2) {
      try { preview.currentTime = video.currentTime; } catch { /* metadata may be changing */ }
    }
    preview.playbackRate = video.playbackRate;
    if (video.paused) {
      if (!preview.paused) preview.pause();
    } else if (preview.paused) {
      preview.play().catch(() => {});
    }
  }
}

function followVideoFrames() {
  if (typeof video.requestVideoFrameCallback !== 'function') return;
  video.requestVideoFrameCallback(() => {
    if (video.paused) return;
    syncPreviewVideos();
    updateFrame();
    followVideoFrames();
  });
}

function setPosition(x, y) {
  horizontal.value = String(Math.round(Math.max(0, Math.min(100, x))));
  vertical.value = String(Math.round(Math.max(0, Math.min(100, y))));
  updateFrame();
  document.dispatchEvent(new Event('captioncut-reframe-change'));
}

function dragTo(event) {
  if (!dragStart || !geometry) return;
  const bounds = video.getBoundingClientRect();
  const frameWidth = bounds.width * geometry.cropWidth / geometry.sourceWidth;
  const frameHeight = bounds.height * geometry.cropHeight / geometry.sourceHeight;
  const horizontalTravel = bounds.width - frameWidth;
  const verticalTravel = bounds.height - frameHeight;
  const left = event.clientX - bounds.left - dragStart.offsetX;
  const top = event.clientY - bounds.top - dragStart.offsetY;
  const x = horizontalTravel ? left / horizontalTravel * 100 : 50;
  const y = verticalTravel ? top / verticalTravel * 100 : 50;
  setPosition(x, y);
}

async function exportReframe() {
  if (hasUnconfirmedRetime()) {
    state.report('请先确认或撤销字幕时间校正，再导出视频。', true);
    updateExportAvailability();
    return;
  }
  exportButton.disabled = true;
  const following = autoFollow();
  state.report(following ? '正在按主体跟随轨迹导出视频…' : '正在按预览构图导出视频…');
  try {
    const result = await state.request('/api/reframe/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        video: state.videoName,
        aspect_ratio: ratioSelect.value,
        mode: following ? 'crop' : modeSelect.value,
        auto_follow: following,
        horizontal: Number(horizontal.value),
        vertical: Number(vertical.value),
        start: state.clipStart(),
        end: state.clipEnd(),
        segments: state.segments,
        offset: state.offsetValue(),
        style: state.subtitleStyle(),
        font_size: state.fontSize(),
        position: state.subtitlePosition()
      })
    });
    state.download(result.url);
    const size = result.width && result.height ? `（${result.width} × ${result.height}）` : '';
    state.report(`视频已导出：${result.name}${size}`);
  } catch (error) {
    state.report(error.message, true);
  } finally {
    updateExportAvailability();
  }
}

function currentSettings() {
  return {
    aspect_ratio: ratioSelect.value,
    mode: modeSelect.value,
    horizontal: Number(horizontal.value),
    vertical: Number(vertical.value)
  };
}

state.getReframe = currentSettings;
state.applyReframe = settings => {
  if (!settings) return;
  if (['9:16', '1:1', 'original'].includes(settings.aspect_ratio)) {
    ratioSelect.value = settings.aspect_ratio;
  }
  if (['crop', 'auto', 'blur'].includes(settings.mode)) modeSelect.value = settings.mode;
  horizontal.value = String(Math.max(0, Math.min(100, Number(settings.horizontal ?? 50))));
  vertical.value = String(Math.max(0, Math.min(100, Number(settings.vertical ?? 50))));
  updateFrame();
  if (autoFollow()) analyzeSubject();
  else updateExportAvailability();
  loadOutputSize();
};

ratioSelect.addEventListener('change', () => {
  updateFrame();
  loadOutputSize();
  document.dispatchEvent(new Event('captioncut-reframe-change'));
});
modeSelect.addEventListener('change', () => {
  updateMode();
});
horizontal.addEventListener('input', () => setPosition(horizontal.value, vertical.value));
vertical.addEventListener('input', () => setPosition(horizontal.value, vertical.value));
exportButton.addEventListener('click', exportReframe);
document.addEventListener('captioncut-retime-change', updateExportAvailability);

cropFrame.addEventListener('pointerdown', event => {
  const frame = cropFrame.getBoundingClientRect();
  dragStart = { offsetX: event.clientX - frame.left, offsetY: event.clientY - frame.top };
  cropFrame.setPointerCapture(event.pointerId);
  event.preventDefault();
});
cropFrame.addEventListener('pointermove', dragTo);
cropFrame.addEventListener('pointerup', () => { dragStart = null; });
cropFrame.addEventListener('pointercancel', () => { dragStart = null; });

video.addEventListener('loadedmetadata', () => {
  if (trajectoryVideoName !== state.videoName) {
    trajectoryPoints = null;
    trajectoryVideoName = null;
    analysisRequest += 1;
    analyzingVideoName = null;
  }
  video.style.aspectRatio = `${video.videoWidth} / ${video.videoHeight}`;
  ratioSelect.disabled = false;
  modeSelect.disabled = false;
  attachPreviewVideos();
  updateFrame();
  loadOutputSize();
  if (autoFollow()) analyzeSubject();
  updateExportAvailability();
});
video.addEventListener('timeupdate', () => { syncPreviewVideos(); updateFrame(); });
video.addEventListener('seeked', () => { syncPreviewVideos(); updateFrame(); });
video.addEventListener('seeking', () => { syncPreviewVideos(); updateFrame(); });
video.addEventListener('play', () => { syncPreviewVideos(); followVideoFrames(); });
video.addEventListener('pause', () => { cropVideo.pause(); backgroundVideo.pause(); });
video.addEventListener('ratechange', () => { syncPreviewVideos(); updateFrame(); });
window.addEventListener('resize', updateFrame);
document.querySelector('#fontSize').addEventListener('input', updateCaption);
document.querySelector('#position').addEventListener('input', updateCaption);
document.addEventListener('captioncut-style-change', updateCaption);
new MutationObserver(updateCaption).observe(document.querySelector('#captionPreview'), {
  childList: true,
  characterData: true,
  subtree: true
});

state.applyReframe(state.pendingReframe);
updateExportAvailability();

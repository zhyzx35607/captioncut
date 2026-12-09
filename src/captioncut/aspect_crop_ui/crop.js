const state = window.captionCutCropState;
const video = state.video;
const cropVideo = document.querySelector('#cropVideo');
const cropFrame = document.querySelector('#cropFrame');
const ratioSelect = document.querySelector('#cropRatio');
const horizontal = document.querySelector('#cropHorizontal');
const vertical = document.querySelector('#cropVertical');
const horizontalValue = document.querySelector('#cropHorizontalValue');
const verticalValue = document.querySelector('#cropVerticalValue');
const resolution = document.querySelector('#cropResolution');
const finalViewport = document.querySelector('#cropFinalViewport');
const cropCaption = document.querySelector('#cropCaption');
const exportButton = document.querySelector('#cropExport');

const ratios = {
  '9:16': 9 / 16,
  '4:5': 4 / 5,
  '3:4': 3 / 4,
  '1:1': 1,
  '16:9': 16 / 9
};
const verticalRatios = new Set(['9:16', '4:5', '3:4']);

let geometry = null;
let outputSize = null;
let dragStart = null;
let infoRequest = 0;

function ratio() {
  return ratios[ratioSelect.value];
}

function cropApiPath(action) {
  const api = verticalRatios.has(ratioSelect.value) ? 'reframe' : 'crop';
  return `/api/${api}/${action}`;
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
  if (!video.videoWidth || !video.videoHeight) return null;
  const [numerator, denominator] = ratioSelect.value.split(':').map(Number);
  let scale = Math.floor(Math.min(video.videoWidth / numerator, video.videoHeight / denominator));
  scale -= scale % 2;
  if (!scale) return null;
  const cropWidth = numerator * scale;
  const cropHeight = denominator * scale;
  const { horizontal: xPercent, vertical: yPercent } = position();
  return {
    x: evenOffset(video.videoWidth - cropWidth, xPercent),
    y: evenOffset(video.videoHeight - cropHeight, yPercent),
    sourceWidth: video.videoWidth,
    sourceHeight: video.videoHeight,
    cropWidth,
    cropHeight
  };
}

function localOutputSize() {
  if (!geometry) return null;
  return { width: geometry.cropWidth, height: geometry.cropHeight };
}

function updateFrame() {
  geometry = calculateGeometry();
  if (!geometry) return;
  const { horizontal: x, vertical: y } = position();
  const horizontalSpace = geometry.sourceWidth - geometry.cropWidth;
  const verticalSpace = geometry.sourceHeight - geometry.cropHeight;
  cropFrame.style.left = `${geometry.x / geometry.sourceWidth * 100}%`;
  cropFrame.style.top = `${geometry.y / geometry.sourceHeight * 100}%`;
  cropFrame.style.width = `${geometry.cropWidth / geometry.sourceWidth * 100}%`;
  cropFrame.style.height = `${geometry.cropHeight / geometry.sourceHeight * 100}%`;
  horizontal.disabled = horizontalSpace === 0;
  vertical.disabled = verticalSpace === 0;
  horizontalValue.value = `${x}%`;
  verticalValue.value = `${y}%`;
  horizontalValue.textContent = `${x}%`;
  verticalValue.textContent = `${y}%`;
  const previewX = horizontalSpace ? geometry.x / horizontalSpace * 100 : 50;
  const previewY = verticalSpace ? geometry.y / verticalSpace * 100 : 50;
  cropVideo.style.objectPosition = `${previewX}% ${previewY}%`;
  finalViewport.style.setProperty('--crop-ratio', String(ratio()));
  updateResolution();
  updateCaption();
}

function updateResolution() {
  const size = outputSize || localOutputSize();
  if (!size || !size.width || !size.height) {
    resolution.textContent = '读取视频尺寸后显示导出分辨率。';
    return;
  }
  resolution.textContent = `导出分辨率 ${size.width} × ${size.height} 像素`;
}

function updateCaption() {
  cropCaption.textContent = state.subtitleCaption();
  const style = state.subtitleStyle();
  const size = outputSize || localOutputSize();
  const scale = size?.height ? finalViewport.clientHeight / size.height : 0;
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
  outputSize = null;
  updateResolution();
  try {
    const result = await state.request(cropApiPath('info'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ video: state.videoName, aspect_ratio: ratioSelect.value })
    });
    if (requestId !== infoRequest) return;
    const width = Number(result.output_width);
    const height = Number(result.output_height);
    if (width > 0 && height > 0) outputSize = { width, height };
    updateResolution();
    updateCaption();
  } catch {
    if (requestId === infoRequest) updateResolution();
  }
}

function attachCropVideo() {
  if (!video.currentSrc) return;
  cropVideo.src = video.currentSrc;
  cropVideo.load();
  cropVideo.addEventListener('loadedmetadata', () => {
    if (Number.isFinite(video.currentTime)) cropVideo.currentTime = video.currentTime;
  }, { once: true });
}

function syncCropVideo() {
  if (cropVideo.readyState < 1) return;
  if (Math.abs(cropVideo.currentTime - video.currentTime) > 0.2) {
    cropVideo.currentTime = video.currentTime;
  }
  if (video.paused) cropVideo.pause();
  else cropVideo.play().catch(() => {});
}

function setPosition(x, y) {
  horizontal.value = String(Math.round(Math.max(0, Math.min(100, x))));
  vertical.value = String(Math.round(Math.max(0, Math.min(100, y))));
  updateFrame();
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

async function exportCrop() {
  exportButton.disabled = true;
  state.report('正在按预览构图导出视频…');
  try {
    const result = await state.request(cropApiPath('export'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        video: state.videoName,
        aspect_ratio: ratioSelect.value,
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
    exportButton.disabled = !state.videoName;
  }
}

ratioSelect.addEventListener('change', () => {
  updateFrame();
  loadOutputSize();
});
horizontal.addEventListener('input', updateFrame);
vertical.addEventListener('input', updateFrame);
exportButton.addEventListener('click', exportCrop);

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
  video.style.aspectRatio = `${video.videoWidth} / ${video.videoHeight}`;
  cropFrame.hidden = false;
  ratioSelect.disabled = false;
  exportButton.disabled = !state.videoName;
  horizontal.disabled = false;
  vertical.disabled = false;
  attachCropVideo();
  updateFrame();
  loadOutputSize();
});
video.addEventListener('timeupdate', syncCropVideo);
video.addEventListener('seeked', syncCropVideo);
video.addEventListener('seeking', syncCropVideo);
video.addEventListener('play', syncCropVideo);
video.addEventListener('pause', () => cropVideo.pause());
video.addEventListener('ratechange', () => { cropVideo.playbackRate = video.playbackRate; });
window.addEventListener('resize', updateFrame);
document.querySelector('#fontSize').addEventListener('input', updateCaption);
document.querySelector('#position').addEventListener('input', updateCaption);
document.addEventListener('captioncut-style-change', updateCaption);
new MutationObserver(updateCaption).observe(document.querySelector('#captionPreview'), {
  childList: true,
  characterData: true,
  subtree: true
});

exportButton.disabled = !state.videoName;

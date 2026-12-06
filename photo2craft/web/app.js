import { createBlockEditor } from './block-editor.js';
import { createViewport, loadModel, releaseModel } from './viewport.js';

const $ = (id) => document.getElementById(id);
const stage = $('stage');
const status = $('status');
const variants = $('variants');
const runSelect = $('result-run');
const library = $('library-list');
const dialog = $('import-dialog');
const form = $('convert-form');
const convertButton = $('convert-example');
const conversionStatus = $('conversion-status');
const conversionDialog = $('conversion-dialog');
const remembered = new Map();
const formatNumber = new Intl.NumberFormat('ko-KR');
const standardExtents = [32, 48, 64];

let catalog, building, runs = new Map(), mode, result, pending, viewport;
let reviewedResult;
let converting = false;

const editor = createBlockEditor(() => {
  viewport?.updateBlocks();
  describeView();
});
try {
  viewport = createViewport(stage, $('model'), editor);
} catch (error) {
  console.error(error);
}

async function requestJSON(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error ?? '로컬 서버에 연결하지 못했습니다.');
  return data;
}

function setStatus(message = '', { busy = false, error = false } = {}) {
  status.textContent = message;
  status.hidden = !message;
  status.classList.toggle('error', error);
  stage.setAttribute('aria-busy', String(busy));
}

function describeView() {
  const slice = editor.slicing;
  const label = $('edit-mode').selectedOptions[0]?.textContent;
  $('model-title').textContent = slice ? `${label} 편집` : '3D 보기';
  $('gesture-help').textContent = slice ? '겉면이나 단면에서 편집할 블록을 드래그하세요.'
    : '드래그 회전 · 휠 확대 · 오른쪽 드래그 이동';
  if (slice || viewport) {
    if (!pending) setStatus();
  } else if (result) {
    setStatus('WebGL을 사용할 수 없습니다. 방향별 블록 편집과 저장은 계속 사용할 수 있습니다.', { error: true });
  }
  $('summary').textContent = result
    ? `${editor.size.join(' × ')} · ${formatNumber.format(editor.displayBlocks.size)}블록${editor.edited ? ' · 편집됨' : ''}`
    : mode === 'model' ? '입력 GLB' : '';
  const displayedResult = editor.result;
  if (reviewedResult !== displayedResult) {
    reviewedResult = displayedResult;
    const notes = displayedResult?.notes ?? [];
    $('notes').replaceChildren(...notes.map((note) => {
      const item = document.createElement('li');
      item.textContent = note;
      return item;
    }));
    $('review').hidden = !notes.length;
  }
}

function updatePhoto() {
  const photo = $('photo');
  const placeholder = $('photo-empty');
  photo.alt = `${building.title} 입력 사진`;
  photo.hidden = !building.photo;
  placeholder.textContent = '함께 저장된 입력 사진이 없습니다.';
  placeholder.hidden = Boolean(building.photo);
  if (building.photo) photo.src = building.photo;
  else photo.removeAttribute('src');
  const credit = $('credit');
  credit.replaceChildren();
  credit.hidden = !building.credit || !building.photo;
  if (!credit.hidden) {
    const link = document.createElement('a');
    link.href = building.credit.page;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = '사진 출처';
    credit.append(`${building.credit.author} · ${building.credit.license} · `, link);
  }
}
$('photo').addEventListener('error', () => {
  $('photo').hidden = true;
  $('photo-empty').hidden = false;
  $('photo-empty').textContent = '입력 사진을 불러오지 못했습니다.';
  $('credit').hidden = true;
});

function fillLibrary() {
  library.replaceChildren(...catalog.buildings.map((item) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'library-card';
    button.dataset.building = item.id;
    const thumbnail = document.createElement(item.photo ? 'img' : 'span');
    thumbnail.className = 'library-thumb';
    if (item.photo) {
      thumbnail.src = item.photo;
      thumbnail.alt = '';
    }
    const content = document.createElement('span');
    const title = document.createElement('strong');
    title.textContent = item.title;
    const metadata = document.createElement('small');
    metadata.textContent = item.resolution ? `GLB ${item.resolution}` : item.model ? '내 GLB' : '저장 결과';
    content.append(title, metadata);
    button.append(thumbnail, content);
    button.addEventListener('click', () => selectBuilding(item.id));
    return button;
  }));
  $('library-count').textContent = `${catalog.buildings.length}개`;
  $('library-count').hidden = !catalog.buildings.length;
  $('library-status').hidden = Boolean(catalog.buildings.length);
  $('library-status').textContent = '내 사진과 GLB를 열어 시작하세요.';
}

function refreshControls() {
  const choices = [];
  if (building.model) choices.push({ id: 'model', variant: '입력 GLB' });
  choices.push(...(runs.get(runSelect.value) ?? []));
  variants.replaceChildren(...choices.map((item) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = item.variant;
    button.dataset.mode = item.id;
    button.addEventListener('click', () => show(item.id));
    return button;
  }));
}

function selectBuilding(id, preferred) {
  building = catalog.buildings.find((item) => item.id === id);
  if (!building) return;
  for (const card of library.children) {
    if (card.dataset.building === id) card.setAttribute('aria-current', 'true');
    else card.removeAttribute('aria-current');
  }
  $('building-title').textContent = building.title;
  const entries = catalog.examples.filter((entry) => entry.building === id);
  const saved = entries.find((entry) => entry.kind === 'saved');
  const info = [building.resolution && `TRELLIS.2 ${building.resolution}`, saved && `저장 보정 ${saved.extent}블록`];
  $('building-info').textContent = info.filter(Boolean).join(' · ');
  $('building-info').hidden = !$('building-info').textContent;
  updatePhoto();

  const rememberedMode = preferred ?? remembered.get(id);
  runs = new Map();
  for (const item of entries) {
    const key = `${item.kind}-${item.extent}`;
    if (!runs.has(key)) runs.set(key, []);
    runs.get(key).push(item);
  }
  runSelect.replaceChildren(...[...runs].map(([key, [item]]) =>
    new Option(`${item.kind === 'saved' ? '저장 보정' : '새 변환'} · ${item.extent}블록`, key),
  ));
  $('result-run-control').hidden = runs.size < 2;
  const previous = entries.find((item) => item.id === rememberedMode);
  if (previous) runSelect.value = `${previous.kind}-${previous.extent}`;
  convertButton.hidden = !building.model;
  refreshControls();
  show(previous?.id ?? (rememberedMode === 'model' && building.model ? 'model' : entries[0]?.id)
    ?? (building.model ? 'model' : undefined));
}

async function show(id) {
  pending?.abort();
  const task = new AbortController();
  pending = task;
  mode = id;
  if (id) remembered.set(building.id, id);
  for (const button of variants.children) button.setAttribute('aria-pressed', String(button.dataset.mode === id));
  result = undefined;
  viewport?.clear();
  editor.open();
  $('review').hidden = true;
  describeView();
  if (!id || (id === 'model' && !viewport)) {
    pending = undefined;
    setStatus(!id ? '표시할 결과가 없습니다.' : '3D 보기에 WebGL이 필요합니다.', { error: Boolean(id) });
    return;
  }
  setStatus(id === 'model' ? '입력 GLB를 불러오는 중…' : '블록을 불러오는 중…', { busy: true });
  try {
    if (id === 'model') {
      const model = await loadModel(building.model, task.signal);
      if (task.signal.aborted) {
        releaseModel(model);
        return;
      }
      viewport.showModel(model, building.front_yaw);
    } else {
      const data = await requestJSON(`/api/examples/${id}`, { signal: task.signal });
      if (task.signal.aborted) return;
      result = data;
      editor.open(result);
      viewport?.showBlocks(result);
    }
    pending = undefined;
    setStatus();
    describeView();
  } catch (error) {
    if (task.signal.aborted) return;
    pending = undefined;
    setStatus(error.message || '3D 데이터를 불러오지 못했습니다.', { error: true });
  }
}

runSelect.addEventListener('change', () => {
  refreshControls();
  const entry = runs.get(runSelect.value)[0];
  show(entry.id);
});

function markConversion(message, state) {
  const error = state === 'error';
  conversionStatus.hidden = !message;
  conversionStatus.textContent = message;
  conversionStatus.classList.toggle('error', error);
  $('conversion-title').textContent = state === 'working' ? '블록 변환 중' : error ? '블록 변환 실패' : '블록 변환 완료';
  $('conversion-message').textContent = message;
  $('conversion-message').classList.toggle('error', error);
  $('conversion-progress').hidden = state !== 'working';
  $('conversion-close').textContent = state === 'working' ? '닫기' : '확인';
}

async function convert(body, target) {
  if (converting) return;
  converting = true;
  convertButton.disabled = $('open-import').disabled = true;
  markConversion('GLB를 블록으로 변환하고 있습니다.', 'working');
  conversionDialog.showModal();
  try {
    const headers = target ? { 'Content-Type': 'application/json' } : undefined;
    const converted = await requestJSON('/api/convert', { method: 'POST', headers, body });
    catalog = await requestJSON('/api/examples');
    fillLibrary();
    if (!target || building?.id === converted.building) {
      selectBuilding(converted.building, converted.example);
    } else {
      library.querySelector(`[data-building="${building.id}"]`)?.setAttribute('aria-current', 'true');
    }
    const title = catalog.buildings.find((item) => item.id === converted.building).title;
    if (!target) form.reset();
    markConversion(`${title} · 최장변 ${converted.extent}블록`, 'complete');
  } catch (error) {
    markConversion(error.message || 'GLB를 변환하지 못했습니다.', 'error');
  } finally {
    converting = false;
    convertButton.disabled = $('open-import').disabled = false;
  }
}

convertButton.addEventListener('click', () => {
  const target = building.id;
  const extent = standardExtents.includes(building.extent) ? building.extent : 48;
  convert(JSON.stringify({ building: target, extent }), target);
});
$('conversion-close').addEventListener('click', () => conversionDialog.close());
$('open-import').addEventListener('click', () => dialog.showModal());
$('close-import').addEventListener('click', () => dialog.close());
form.addEventListener('submit', (event) => {
  event.preventDefault();
  const body = new FormData(form);
  dialog.close();
  convert(body);
});

try {
  catalog = await requestJSON('/api/examples');
  fillLibrary();
  if (catalog.buildings.length) selectBuilding(catalog.buildings[0].id);
  else setStatus('내 사진과 GLB를 열어 시작하세요.');
} catch (error) {
  $('library-status').textContent = '건축물 목록에 연결하지 못했습니다.';
  setStatus('로컬 Photo2Craft 서버가 실행 중인지 확인해 주세요.', { error: true });
}

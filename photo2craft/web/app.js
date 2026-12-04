import * as THREE from 'three';
import { OrbitControls } from 'three/addons/OrbitControls.js';
import { createBlockEditor } from './block-editor.js';

const $ = (id) => document.getElementById(id);
const stage = $('stage');
const canvas = $('model');
const reference = $('reference');
const extent = $('extent');
const conversionForm = $('convert-form');
const convertExample = $('convert-example');
const conversionStatus = $('conversion-status');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
const scene = new THREE.Scene();
scene.background = new THREE.Color('#edf2f6');
scene.add(new THREE.HemisphereLight(0xffffff, 0x8796a0, 2.4));
const light = new THREE.DirectionalLight(0xffffff, 2.4);
light.position.set(-40, 80, -50);
scene.add(light);
const camera = new THREE.OrthographicCamera(-40, 40, 40, -40, .1, 2000);
const clayCamera = new THREE.PerspectiveCamera(36, 1, .1, 2000);
const orbitBackground = scene.background;
const clayBackground = new THREE.Color(0x000000);
const controls = new OrbitControls(camera, canvas);
controls.listenToKeyEvents(canvas);
controls.minZoom = .4;
controls.maxZoom = 6;
controls.minPolarAngle = .05;
controls.maxPolarAngle = Math.PI - .05;
const grid = new THREE.GridHelper(160, 40, 0xbdcad4, 0xd5e0e7);
grid.position.y = -.06;
scene.add(grid);
const selectionBox = new THREE.Box3Helper(new THREE.Box3(), 0xfa8845);
selectionBox.visible = false;
selectionBox.material.depthTest = false;
selectionBox.renderOrder = 1;
scene.add(selectionBox);

let mesh, current, catalog, activeClay;
let span = 80, distance = 150, generation = 0, pending;
let converting = false;
const lastVariant = new Map();
const target = new THREE.Vector3();
const viewButtons = [...document.querySelectorAll('[data-view]')];
const raycaster = new THREE.Raycaster();
const pointer = new THREE.Vector2();
let press, renderedRows = [];
const editor = createBlockEditor(() => {
  updateGestures();
  updateSummary();
  if (!editor.slicing) {
    renderBlocks(current);
    draw();
  }
});

function modelViewport(width, height) {
  if (!activeClay) return [0, 0, width, height];
  const square = Math.max(1, Math.min(width, height) - 28);
  return [(width - square) / 2, (height - square) / 2, square, square];
}

function draw() {
  const width = stage.clientWidth, height = stage.clientHeight;
  if (!width || !height) return;
  scene.background = activeClay ? clayBackground : orbitBackground;
  grid.visible = !activeClay;
  renderer.setViewport(...modelViewport(width, height));
  renderer.render(scene, activeClay ? clayCamera : camera);
}
controls.addEventListener('change', draw);
function clearViewSelection() { viewButtons.forEach((b) => b.setAttribute('aria-pressed', 'false')); }
controls.addEventListener('start', clearViewSelection);
canvas.addEventListener('keydown', (event) => {
  if (event.key.startsWith('Arrow')) clearViewSelection();
  if (event.key === 'Escape') editor.cancelSelection();
});
function resize() {
  const width = stage.clientWidth, height = stage.clientHeight;
  if (!width || !height) return;
  renderer.setSize(width, height, false);
  camera.left = -span * width / height / 2;
  camera.right = -camera.left;
  camera.top = span / 2;
  camera.bottom = -camera.top;
  camera.updateProjectionMatrix();
  draw();
}
new ResizeObserver(resize).observe(stage);

function setView(name) {
  if (!current) return;
  const yaw = name === 'front' ? 0 : name === 'side' ? 90 : name === 'back' ? 180 : current.view === 'front_left' ? -35 : current.view === 'front' ? 0 : 35;
  const elevation = name === 'reset' ? 18 : 0;
  const a = THREE.MathUtils.degToRad(yaw), b = THREE.MathUtils.degToRad(elevation);
  controls.target.copy(target);
  camera.position.copy(target).add(new THREE.Vector3(Math.sin(a)*Math.cos(b), Math.sin(b), Math.cos(a)*Math.cos(b)).multiplyScalar(distance));
  camera.zoom = 1;
  camera.updateProjectionMatrix();
  controls.update();
  camera.updateMatrixWorld();
  const [w, h, d] = current.size;
  const projected = [];
  for (const x of [-w/2, w/2]) for (const y of [0, h]) for (const z of [-d/2, d/2]) {
    projected.push(new THREE.Vector3(x, y, z).applyMatrix4(camera.matrixWorldInverse));
  }
  const width = Math.max(...projected.map((p) => p.x)) - Math.min(...projected.map((p) => p.x));
  const height = Math.max(...projected.map((p) => p.y)) - Math.min(...projected.map((p) => p.y));
  span = Math.max(height, width / (stage.clientWidth/stage.clientHeight)) * 1.2;
  resize();
  viewButtons.forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.view === name)));
  draw();
}
viewButtons.forEach((button) => button.addEventListener('click', () => {
  if (activeClay) {
    reference.value = 'photo';
    showReference();
  }
  setView(button.dataset.view);
}));

function updateGestures() {
  controls.enabled = !activeClay && !editor.slicing;
  $('model-title').textContent = editor.slicing ? $('edit-mode').selectedOptions[0].textContent : '3D 건축물';
  $('gesture-help').textContent = editor.slicing ? '겉면을 보거나 단면의 깊이를 골라 드래그합니다.'
    : activeClay ? '미리보기와 같은 카메라입니다. 시점 버튼을 누르면 자유 회전으로 돌아갑니다.'
      : '드래그 회전 · 휠 확대 · 오른쪽 드래그·방향키 이동';
}

function showReference() {
  const wasClay = activeClay;
  activeClay = current.clay?.find((view) => String(view.index) === reference.value);
  const photo = $('photo');
  const credit = $('credit');
  const local = current.clay_source === 'local_glb';
  const referenceName = local ? 'GLB' : 'Clay';
  const url = activeClay?.url ?? current.photo;
  photo.hidden = !url;
  $('reference-empty').hidden = Boolean(url);
  if (url) photo.src = url;
  else photo.removeAttribute('src');
  $('photo-title').textContent = activeClay ? `${referenceName} 미리보기` : '원본 사진';
  photo.alt = activeClay ? `${referenceName} 시점 ${activeClay.index + 1}` : `${current.title} 원본 사진`;
  credit.replaceChildren();
  stage.dataset.clay = String(Boolean(activeClay));
  updateGestures();

  if (activeClay) {
    const { target: center, radius, fov } = current.clay_camera;
    const a = THREE.MathUtils.degToRad(activeClay.yaw), b = THREE.MathUtils.degToRad(activeClay.elevation);
    const look = new THREE.Vector3(...center);
    clayCamera.fov = fov;
    clayCamera.position.copy(look).addScaledVector(
      new THREE.Vector3(Math.sin(a) * Math.cos(b), Math.sin(b), Math.cos(a) * Math.cos(b)), radius,
    );
    clayCamera.lookAt(look);
    clayCamera.updateProjectionMatrix();
    clearViewSelection();
    const percent = (value) => `${(100 * value).toFixed(1)}%`;
    credit.textContent = local ? 'GLB에서 로컬로 렌더링한 시점입니다.' : activeClay.matched
      ? `GLB와 Clay 윤곽 일치 ${percent(activeClay.alignment)}`
      : '윤곽 정렬이 낮아 이 시점을 외곽 보정에서 제외했습니다.';
  } else if (current.credit) {
    const link = document.createElement('a');
    link.textContent = '사진 출처';
    link.href = current.credit.page;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    credit.append(`${current.credit.author} · ${current.credit.license} `, link);
  }
  if (wasClay && !activeClay) setView('reset');
  else draw();
}

reference.addEventListener('change', showReference);

function renderBlocks(data) {
  if (mesh) {
    scene.remove(mesh);
    mesh.geometry.dispose();
    mesh.material.dispose();
    mesh.dispose();
  }
  const { size } = data;
  const { selected, bounds, pending } = editor;
  const entries = new Map(editor.blocks);
  for (const [key, name] of pending ?? []) {
    if (name !== null) entries.set(key, [...key.split(',').map(Number), name]);
  }
  mesh = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshLambertMaterial(), entries.size);
  const matrix = new THREE.Matrix4();
  const colors = new Map(Object.entries(data.colors).map(([name, color]) => [name, new THREE.Color(color)]));
  const highlight = new THREE.Color('#d74b15');
  const additionColor = new THREE.Color('#67c8b0');
  const fallback = new THREE.Color('#f000ff');
  renderedRows = [];
  for (const [key, [x, y, z, name]] of entries) {
    // Data: +x is screen-right and +z goes back. Map data z to Three's -z
    // so its right-handed camera matches the CPU preview rather than mirroring it.
    matrix.makeTranslation(x+.5-size[0]/2, y+.5, size[2]/2-z-.5);
    mesh.setMatrixAt(renderedRows.length, matrix);
    const color = pending?.has(key) ? (pending.get(key) === null ? highlight : additionColor)
      : selected.has(key) ? highlight : (colors.get(name) ?? fallback);
    mesh.setColorAt(renderedRows.length, color);
    renderedRows.push(key);
  }
  mesh.instanceMatrix.needsUpdate = true;
  mesh.instanceColor.needsUpdate = true;
  mesh.computeBoundingSphere();
  scene.add(mesh);
  selectionBox.visible = Boolean(bounds);
  if (bounds) {
    const [[x0, y0, z0], [x1, y1, z1]] = bounds;
    selectionBox.box.min.set(x0-size[0]/2, y0, size[2]/2-z1-1);
    selectionBox.box.max.set(x1+1-size[0]/2, y1+1, size[2]/2-z0);
  }
  stage.dataset.editing = String(editor.active);
}

canvas.addEventListener('pointerdown', (event) => {
  if (editor.active && event.isPrimary && event.button === 0) {
    press = { id: event.pointerId, x: event.clientX, y: event.clientY };
  }
});
function cancelDraggedPress(event) {
  if (press?.id === event.pointerId && Math.hypot(event.clientX-press.x, event.clientY-press.y) > 5) press = undefined;
}
canvas.addEventListener('pointermove', cancelDraggedPress);
canvas.addEventListener('pointercancel', () => { press = undefined; });
canvas.addEventListener('pointerup', (event) => {
  cancelDraggedPress(event);
  if (press?.id !== event.pointerId) return;
  press = undefined;
  if (!editor.active) return;
  const rect = canvas.getBoundingClientRect();
  const [x, y, w, h] = modelViewport(rect.width, rect.height);
  const px = (event.clientX - rect.left - x) / w;
  const py = (event.clientY - rect.top - y) / h;
  if (px < 0 || px > 1 || py < 0 || py > 1) return;
  pointer.set(2 * px - 1, 1 - 2 * py);
  raycaster.setFromCamera(pointer, activeClay ? clayCamera : camera);
  const hit = raycaster.intersectObject(mesh, false)[0];
  if (hit) editor.pick(renderedRows[hit.instanceId]);
});

function renderBuilding(data) {
  renderBlocks(data);
  const { size } = data;
  target.set(0, size[1]/2, 0);
  span = Math.hypot(...size) * 1.12;
  distance = Math.max(...size)*3;
  resize();
  setView('reset');
}

function updateSummary() {
  const blockCount = editor.blocks.size;
  $('variant-label').textContent = editor.edited ? '편집 결과' : current.variant;
  $('summary').textContent = `${current.size.join(' × ')} 블록 · ${blockCount.toLocaleString('ko-KR')}개`;
}

function status(text, error=false) {
  const box = $('status');
  box.hidden = false;
  box.className = 'status' + (error ? ' error' : '');
  const content = document.createElement('div');
  content.textContent = text;
  if (error) {
    const button = document.createElement('button');
    button.textContent = '다시 불러오기';
    button.addEventListener('click', () => location.reload());
    content.append(document.createElement('br'), button);
  }
  box.replaceChildren(content);
}

async function getJSON(url, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function loadExample(id) {
  const request = ++generation;
  pending?.abort();
  pending = new AbortController();
  stage.setAttribute('aria-busy', 'true');
  viewButtons.forEach((b) => { b.disabled = true; });
  editor.open();
  press = undefined;
  status('건축물 불러오는 중…');
  try {
    const data = await getJSON('/api/examples/' + encodeURIComponent(id), pending.signal);
    if (request !== generation) return;
    const selectedReference = current?.building === data.building && activeClay ? String(activeClay.index) : 'photo';
    const clayViews = data.clay ?? [];
    const referenceValues = ['photo', ...clayViews.map((view) => String(view.index))];
    current = data;
    lastVariant.set(`${data.building}/${data.extent ?? null}`, data.id);
    activeClay = undefined;
    controls.enabled = true;
    editor.open(data);
    renderBuilding(data);
    const referenceName = data.clay_source === 'local_glb' ? 'GLB' : 'Clay';
    reference.replaceChildren(new Option('원본 사진', 'photo'), ...clayViews.map(
      (view) => new Option(`${referenceName} ${view.index + 1}`, String(view.index)),
    ));
    reference.hidden = !clayViews.length;
    reference.value = referenceValues.includes(selectedReference) ? selectedReference : 'photo';
    showReference();
    $('photo-name').textContent = data.title;
    $('photo-name').hidden = !reference.hidden;
    updateSummary();
    $('notes').replaceChildren(...data.notes.map((text) => {
      const li = document.createElement('li'); li.textContent = text; return li;
    }));
    document.querySelectorAll('[data-example]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.example === id)));
    $('status').hidden = true;
    stage.setAttribute('aria-busy', 'false');
    viewButtons.forEach((b) => { b.disabled = false; });
  } catch (error) {
    if (error.name === 'AbortError' || request !== generation) return;
    stage.setAttribute('aria-busy', 'false');
    status('건축물을 불러오지 못했습니다. 로컬 서버가 실행 중인지 확인해 주세요.', true);
  }
}

function showVariants(variants, preferred, preferredId) {
  const isConverted = (entry) => entry.id.startsWith(`${entry.building}-converted-`);
  const mixed = variants.some(isConverted) && variants.some((entry) => !isConverted(entry));
  $('variants').replaceChildren(...variants.map((variant) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = mixed ? (isConverted(variant) ? '새 변환 ' : '저장 예제 ') + variant.variant : variant.variant;
    button.dataset.example = variant.id;
    button.setAttribute('aria-pressed', 'false');
    button.addEventListener('click', () => loadExample(variant.id));
    return button;
  }));
  const initial = variants.find((variant) => variant.id === preferredId) ??
    variants.find((variant) => variant.variant === preferred) ?? variants[0];
  loadExample(initial.id);
}

function selectBuilding(id, preferredSize, preferredId) {
  const entries = catalog.filter((item) => item.building === id);
  const convertible = entries.some((entry) => entry.convertible);
  const available = entries.map((entry) => entry.extent).filter(Number.isInteger);
  const sizes = [...new Set([...available, ...(convertible ? [32, 48, 64] : [])])].sort((a, b) => a - b);
  const start = preferredSize ?? entries[0].extent;
  convertExample.hidden = !convertible;
  $('extent-control').hidden = sizes.length < 2;
  extent.replaceChildren(...sizes.map((size) => new Option(`${size}블록`, String(size))));
  extent.value = String(start);
  showVariants(entries.filter((entry) => entry.extent === start), undefined, preferredId ?? lastVariant.get(`${id}/${start}`));
}

function populateBuildings() {
  const unique = [...new Map(catalog.map((entry) => [entry.building, entry])).values()];
  $('building').replaceChildren(...unique.map((entry) => new Option(entry.title, entry.building)));
  return unique;
}

async function convert(body) {
  if (converting) return;
  converting = true;
  const previousSize = current?.extent;
  const form = body instanceof FormData;
  const submit = conversionForm.querySelector('button');
  $('building').disabled = extent.disabled = submit.disabled = convertExample.disabled = true;
  conversionStatus.hidden = false;
  conversionStatus.textContent = 'GLB에서 블록과 미리보기를 만드는 중입니다…';
  try {
    const response = await fetch('/api/convert', {
      method: 'POST',
      ...(form ? { body } : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'GLB를 변환하지 못했습니다.');
    catalog = (await getJSON('/api/examples')).examples;
    populateBuildings();
    $('building').value = result.building;
    selectBuilding(result.building, result.extent, result.example);
    conversionStatus.textContent = `최장변 ${result.extent}블록으로 변환했습니다.`;
  } catch (error) {
    if (previousSize !== undefined) extent.value = String(previousSize);
    conversionStatus.textContent = error.message;
  } finally {
    converting = false;
    $('building').disabled = extent.disabled = submit.disabled = convertExample.disabled = false;
  }
}

convertExample.addEventListener('click', () => convert({ building: $('building').value, extent: Number(extent.value) }));
conversionForm.addEventListener('submit', (event) => {
  event.preventDefault();
  convert(new FormData(conversionForm));
});
$('building').addEventListener('change', (event) => selectBuilding(event.target.value));
extent.addEventListener('change', () => {
  const building = $('building').value;
  const size = Number(extent.value);
  const entries = catalog.filter((entry) => entry.building === building && entry.extent === size);
  if (entries.length) {
    showVariants(entries, current?.building === building ? current.variant : undefined, lastVariant.get(`${building}/${size}`));
  } else {
    convert({ building, extent: size });
  }
});
$('photo').addEventListener('error', () => {
  $('photo').alt = '비교 이미지를 불러오지 못했습니다.';
});

try {
  catalog = (await getJSON('/api/examples')).examples;
  if (!catalog.length) throw new Error('empty catalog');
  const unique = populateBuildings();
  $('building').disabled = false;
  selectBuilding(unique[0].building);
} catch {
  status('예제 목록을 불러오지 못했습니다. 로컬 서버가 실행 중인지 확인해 주세요.', true);
}

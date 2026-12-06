import * as THREE from 'three';
import { OrbitControls } from 'three/addons/OrbitControls.js';

const viewYaw = { front: 0, side: 90, left: -90, back: 180, reset: 32 };

export function createViewport(stage, canvas, editor) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  const scene = new THREE.Scene();
  scene.background = new THREE.Color('#191f1b');
  scene.add(new THREE.HemisphereLight(0xffffff, 0xa4aa9c, 2.4));
  const light = new THREE.DirectionalLight(0xffffff, 2.4);
  const lightDirection = new THREE.Vector3();
  scene.add(light);
  const camera = new THREE.OrthographicCamera(-40, 40, 40, -40, .1, 1000);
  const controls = new OrbitControls(camera, canvas);
  controls.listenToKeyEvents(canvas);
  controls.minZoom = .35;
  controls.maxZoom = 8;
  controls.minPolarAngle = .02;
  controls.maxPolarAngle = Math.PI - .02;
  const grid = new THREE.GridHelper(160, 40, 0x515f50, 0x353f35);
  grid.position.y = -.06;
  grid.visible = false;
  scene.add(grid);
  const outline = new THREE.Box3Helper(new THREE.Box3(), 0xfc914f);
  outline.visible = false;
  outline.material.depthTest = false;
  outline.renderOrder = 1;
  scene.add(outline);

  const buttons = [...document.querySelectorAll('[data-view]')];
  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2();
  const center = new THREE.Vector3();
  let object, size, blockResult, renderedRows, press, preset;
  let span = 80;

  function draw() {
    lightDirection.subVectors(camera.position, controls.target).setY(0).normalize();
    light.position.set(lightDirection.x * 50, 80, lightDirection.z * 50);
    renderer.render(scene, camera);
  }

  function resize() {
    const { clientWidth: width, clientHeight: height } = stage;
    if (!width || !height) return;
    const aspect = width / height;
    if (preset) {
      const [w, h, d] = size;
      const points = [];
      for (const x of [-w / 2, w / 2]) for (const y of [0, h]) for (const z of [-d / 2, d / 2]) {
        points.push(new THREE.Vector3(x, y, z).applyMatrix4(camera.matrixWorldInverse));
      }
      const spread = (axis) => Math.max(...points.map((p) => p[axis])) - Math.min(...points.map((p) => p[axis]));
      span = Math.max(spread('y'), spread('x') / aspect) * 1.22;
    }
    renderer.setSize(width, height, false);
    camera.left = -span * aspect / 2;
    camera.right = -camera.left;
    camera.top = span / 2;
    camera.bottom = -camera.top;
    camera.updateProjectionMatrix();
    draw();
  }

  function selectPreset(name) {
    preset = name;
    for (const button of buttons) button.setAttribute('aria-pressed', String(button.dataset.view === name));
  }

  function setView(name) {
    if (!object || editor.slicing) return;
    const yaw = THREE.MathUtils.degToRad(viewYaw[name]);
    const elevation = name === 'reset' ? THREE.MathUtils.degToRad(19) : 0;
    center.set(0, size[1] / 2, 0);
    controls.target.copy(center);
    const distance = Math.max(...size) * 3;
    camera.position.copy(center).addScaledVector(new THREE.Vector3(
      Math.sin(yaw) * Math.cos(elevation), Math.sin(elevation), Math.cos(yaw) * Math.cos(elevation),
    ), distance);
    camera.zoom = 1;
    controls.update();
    camera.updateMatrixWorld();
    selectPreset(name);
    resize();
  }

  function disposeObject() {
    if (!object) return;
    scene.remove(object);
    if (object.isInstancedMesh) object.dispose();
    releaseModel(object);
    object = undefined;
  }

  function clear() {
    disposeObject();
    blockResult = press = undefined;
    outline.visible = grid.visible = false;
    selectPreset(undefined);
    syncControls();
    draw();
  }

  function syncControls() {
    controls.enabled = Boolean(object) && !editor.slicing;
    for (const button of buttons) button.disabled = !controls.enabled;
    stage.dataset.editing = String(editor.active);
  }

  function updateBlocks() {
    syncControls();
    if (!blockResult || editor.slicing) return;
    disposeObject();
    const { selected, bounds, pending, colorPreview } = editor;
    const nextSize = editor.size;
    const sizeChanged = size.some((length, axis) => length !== nextSize[axis]);
    size = nextSize;
    const entries = new Map(editor.displayBlocks);
    for (const [key, name] of pending ?? []) {
      if (name !== null) entries.set(key, [...key.split(',').map(Number), name]);
    }
    object = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshLambertMaterial(), entries.size);
    const matrix = new THREE.Matrix4();
    const colors = new Map(Object.entries(blockResult.colors).map(([name, color]) => [name, new THREE.Color(color)]));
    const highlight = new THREE.Color('#d74b15');
    const additionColor = new THREE.Color('#67c8b0');
    const fallback = new THREE.Color('#f000ff');
    renderedRows = [];
    for (const [key, [x, y, z, name]] of entries) {
      // Block coordinates have +z pointing into the building. Three.js uses +z for the front camera.
      matrix.makeTranslation(x + .5 - size[0] / 2, y + .5, size[2] / 2 - z - .5);
      object.setMatrixAt(renderedRows.length, matrix);
      const color = pending?.has(key) ? (pending.get(key) === null ? highlight : additionColor)
        : !colorPreview?.size && selected.has(key) ? highlight
        : (colors.get(colorPreview?.get(key) ?? name) ?? fallback);
      object.setColorAt(renderedRows.length, color);
      renderedRows.push(key);
    }
    object.instanceMatrix.needsUpdate = true;
    object.instanceColor.needsUpdate = true;
    object.computeBoundingSphere();
    scene.add(object);
    outline.visible = Boolean(bounds);
    if (bounds) {
      const [[x0, y0, z0], [x1, y1, z1]] = bounds;
      outline.box.min.set(x0 - size[0] / 2, y0, size[2] / 2 - z1 - 1);
      outline.box.max.set(x1 + 1 - size[0] / 2, y1 + 1, size[2] / 2 - z0);
    }
    syncControls();
    if (sizeChanged) setView(preset ?? 'reset');
    else draw();
  }

  controls.addEventListener('change', draw);
  controls.addEventListener('start', () => selectPreset(undefined));
  canvas.addEventListener('keydown', (event) => {
    if (event.key.startsWith('Arrow')) selectPreset(undefined);
    if (event.key === 'Escape') editor.cancelSelection();
  });
  for (const button of buttons) button.addEventListener('click', () => setView(button.dataset.view));
  new ResizeObserver(resize).observe(stage);

  canvas.addEventListener('pointerdown', (event) => {
    if (editor.active && event.isPrimary && event.button === 0) {
      press = { id: event.pointerId, x: event.clientX, y: event.clientY };
    }
  });
  function cancelDraggedPress(event) {
    if (press?.id === event.pointerId && Math.hypot(event.clientX - press.x, event.clientY - press.y) > 5) press = undefined;
  }
  canvas.addEventListener('pointermove', cancelDraggedPress);
  canvas.addEventListener('pointercancel', () => { press = undefined; });
  canvas.addEventListener('pointerup', (event) => {
    cancelDraggedPress(event);
    if (press?.id !== event.pointerId) return;
    press = undefined;
    if (!editor.active || !object?.isInstancedMesh) return;
    const rect = canvas.getBoundingClientRect();
    const x = (event.clientX - rect.left) / rect.width;
    const y = (event.clientY - rect.top) / rect.height;
    if (x < 0 || x > 1 || y < 0 || y > 1) return;
    pointer.set(2 * x - 1, 1 - 2 * y);
    raycaster.setFromCamera(pointer, camera);
    const hit = raycaster.intersectObject(object, false)[0];
    if (hit) editor.pick(renderedRows[hit.instanceId]);
  });

  return {
    clear,
    updateBlocks,
    showBlocks(result) {
      clear();
      blockResult = result;
      size = result.size;
      grid.visible = true;
      updateBlocks();
      setView('reset');
    },
    showModel(model, yaw) {
      clear();
      const oriented = new THREE.Group();
      oriented.rotation.y = -THREE.MathUtils.degToRad(yaw);
      oriented.add(model);
      const bounds = new THREE.Box3().setFromObject(oriented, true);
      size = bounds.getSize(new THREE.Vector3()).toArray();
      const longest = Math.max(...size);
      if (!Number.isFinite(longest) || longest <= 0) {
        releaseModel(oriented);
        throw new Error('GLB에서 표시할 건물 표면을 찾지 못했습니다.');
      }
      const scale = 48 / longest;
      const shift = bounds.getCenter(new THREE.Vector3());
      shift.y = bounds.min.y;
      oriented.scale.setScalar(scale);
      oriented.position.copy(shift.multiplyScalar(-scale));
      size = size.map((value) => value * scale);
      object = oriented;
      scene.add(object);
      grid.visible = true;
      syncControls();
      setView('reset');
    },
  };
}

export async function loadModel(url, signal) {
  const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js');
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error('입력 GLB를 읽지 못했습니다.');
  const manager = new THREE.LoadingManager();
  manager.setURLModifier((resource) => {
    if (resource.startsWith('blob:') || resource.startsWith('data:')) return resource;
    throw new Error('텍스처와 메시가 파일에 포함된 GLB를 사용해 주세요.');
  });
  return (await new GLTFLoader(manager).parseAsync(await response.arrayBuffer(), '')).scene;
}

export function releaseModel(object) {
  const materials = new Set(), textures = new Set(), geometries = new Set();
  object.traverse((child) => {
    if (child.geometry) geometries.add(child.geometry);
    for (const material of [].concat(child.material ?? [])) materials.add(material);
  });
  for (const geometry of geometries) geometry.dispose();
  for (const material of materials) {
    for (const value of Object.values(material)) if (value?.isTexture) textures.add(value);
    material.dispose();
  }
  for (const texture of textures) texture.dispose();
  for (const image of new Set([...textures].map((texture) => texture.source.data))) image?.close?.();
}

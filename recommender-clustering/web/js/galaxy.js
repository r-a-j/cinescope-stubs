// ==========================================
// 3D CLUSTER GALAXY (WEBGL2 + COLUMNAR BUFFERS)
// ==========================================
let galaxyClusterLabels = new Map();

function galaxyPointCount(snapshot = state.clusterSnapshot) {
  if (!snapshot) return 0;
  if (snapshot.columns) return snapshot.columns.count || 0;
  return snapshot.points ? snapshot.points.length : 0;
}

function getGalaxyPoint(index, snapshot = state.clusterSnapshot) {
  if (!snapshot || index < 0) return null;
  if (snapshot.columns) {
    const c = snapshot.columns;
    if (index >= (c.count || 0)) return null;
    const cid = c.clusterId[index];
    const ucode = c.userState[index];
    return {
      mediaType: c.mediaType[index] === 1 ? 'tv' : 'movie',
      tmdbId: c.tmdbId[index],
      clusterId: cid,
      clusterLabel: galaxyClusterLabels.get(Number(cid)) || 'Unclustered',
      x: c.x[index],
      y: c.y[index],
      z: c.z[index],
      title: c.title[index],
      year: c.year[index],
      weightedRating: c.weightedRating[index],
      posterPath: c.posterPath ? (c.posterPath[index] || null) : null,
      userState: ucode === 1 ? 'watched' : ucode === 2 ? 'watchlist' : null
    };
  }
  return snapshot.points?.[index] || null;
}

async function loadClusters(showOverlay = true) {
  if (!elements.clusterCanvas || !state.phase2ApiAvailable) return;
  const mediaFilter = elements.clusterMediaSelect?.value || 'all';
  if (showOverlay) {
    setGalaxyLoader(true, 'LOADING 3D GALAXY', 'Loading the 3D cluster projection…');
  }
  try {
    const snapshot = await requestJson(`/api/clusters?mediaType=${mediaFilter}`, {
      busyLabel: 'Loading 3D cluster galaxy…'
    });
    state.clusterSnapshot = snapshot;
    galaxyTooltipPointIndex = -1;
    state.clusterProjectionDirty = Boolean(snapshot.projectionDirty);
    state.clusterProjectionRunning = Boolean(snapshot.projectionRunning);
    galaxyClusterLabels = new Map(
      (snapshot.clusters || []).map((cl) => [Number(cl.clusterId), cl.label])
    );
    const totalPts = galaxyPointCount(snapshot);

    if (elements.clusterFilter) {
      const prev = elements.clusterFilter.value;
      elements.clusterFilter.replaceChildren(new Option('All thematic clusters', ''));
      for (const cl of snapshot.clusters || []) {
        elements.clusterFilter.add(
          new Option(`#${cl.clusterId} ${cl.label} (${cl.size})`, String(cl.clusterId))
        );
      }
      elements.clusterFilter.value = prev;
    }

    if (!snapshot.available || !snapshot.run) {
      elements.clusterMetaBadge.textContent = 'Not computed yet';
      elements.clusterPills.replaceChildren();
      if (elements.galaxyPointCount) elements.galaxyPointCount.textContent = '0 TITLES';
      if (elements.galaxyRefreshState) {
        elements.galaxyRefreshState.textContent = snapshot.projectionRunning
          ? 'BUILDING PROJECTION'
          : snapshot.projectionDirty
            ? 'READY TO RECOMPUTE'
            : 'NO PROJECTION YET';
      }
      drawGalaxyCanvas();
      if (snapshot.projectionRunning) startClusterStatusPolling();
      else stopClusterStatusPolling();
      return;
    }

    const r = snapshot.run;
    const silPart =
      r.silhouetteScore !== null && r.silhouetteScore !== undefined
        ? ` · Silhouette ${Number(r.silhouetteScore).toFixed(3)}`
        : '';
    elements.clusterMetaBadge.textContent =
      `${r.algorithm.toUpperCase()} · ${formatNumber(r.clusterCount)} clusters · ${formatNumber(r.itemCount)} titles${silPart}`;
    if (elements.galaxyPointCount) {
      elements.galaxyPointCount.textContent = `${formatNumber(totalPts)} TITLES`;
    }
    if (elements.galaxyRefreshState) {
      elements.galaxyRefreshState.textContent = snapshot.projectionRunning
        ? 'UPDATING CATALOG'
        : snapshot.projectionDirty
          ? 'NEW DATA · CLICK RECOMPUTE'
          : 'COLUMNAR · GPU RENDERED';
    }

    elements.clusterPills.replaceChildren();
    const allPill = node(
      'button',
      `cluster-pill${state.activeGalaxyCluster === null ? ' active' : ''}`,
      `All titles (${formatNumber(totalPts)})`
    );
    allPill.type = 'button';
    allPill.addEventListener('click', () => {
      state.activeGalaxyCluster = null;
      state.clusterFilter = '';
      if (elements.clusterFilter) elements.clusterFilter.value = '';
      renderClusterPillSelection();
      flyGalaxyTo(0, 0, 0, 3.25);
      loadMovies().catch(() => {});
    });
    elements.clusterPills.append(allPill);

    for (const cl of snapshot.clusters || []) {
      const pill = node(
        'button',
        `cluster-pill${state.activeGalaxyCluster === cl.clusterId ? ' active' : ''}`
      );
      pill.type = 'button';
      pill.dataset.clusterId = String(cl.clusterId);
      const swatch = node('span', 'cluster-swatch');
      swatch.style.background = clusterColor(cl.clusterId);
      pill.append(swatch, node('span', '', `${cl.label} · ${cl.size}`));
      pill.addEventListener('click', () => {
        state.activeGalaxyCluster =
          state.activeGalaxyCluster === cl.clusterId ? null : cl.clusterId;
        state.clusterFilter =
          state.activeGalaxyCluster === null ? '' : String(state.activeGalaxyCluster);
        if (elements.clusterFilter) elements.clusterFilter.value = state.clusterFilter;
        state.page = 1;
        renderClusterPillSelection();
        flyGalaxyToCluster(state.activeGalaxyCluster);
        loadMovies().catch(() => {});
      });
      elements.clusterPills.append(pill);
    }

    drawGalaxyCanvas();
    if (snapshot.projectionRunning) {
      startClusterStatusPolling();
    } else {
      stopClusterStatusPolling();
    }
  } finally {
    setGalaxyLoader(false);
  }
}

function renderClusterPillSelection() {
  for (const btn of elements.clusterPills.querySelectorAll('.cluster-pill')) {
    const cid = btn.dataset.clusterId;
    const isAct =
      cid === undefined
        ? state.activeGalaxyCluster === null
        : Number(cid) === state.activeGalaxyCluster;
    btn.classList.toggle('active', isAct);
  }
}

const galaxyVertexShader = `#version 300 es
precision highp float;
layout(location = 0) in vec3 a_position;
layout(location = 1) in vec4 a_color;
layout(location = 2) in float a_size;
layout(location = 3) in int a_clusterId;
uniform float u_yaw;
uniform float u_pitch;
uniform float u_distance;
uniform vec3 u_target;
uniform float u_aspect;
uniform float u_pixelRatio;
uniform int u_selectedIndex;
uniform int u_pickMode;
out vec4 v_color;
flat out int v_clusterId;
flat out uint v_id;
flat out int v_selected;
void main() {
  vec3 pos = a_position - u_target;
  float cy = cos(u_yaw);
  float sy = sin(u_yaw);
  float cp = cos(u_pitch);
  float sp = sin(u_pitch);
  vec3 rotated = vec3(
    pos.x * cy - pos.z * sy,
    pos.x * sy * sp + pos.y * cp + pos.z * cy * sp,
    pos.x * sy * cp - pos.y * sp + pos.z * cy * cp
  );
  float depth = u_distance - rotated.z;
  if (depth <= 0.08) {
    gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
    gl_PointSize = 0.0;
    return;
  }
  float focal = 1.65;
  gl_Position = vec4(
    rotated.x * focal / u_aspect,
    rotated.y * focal,
    depth * 1.0134 - 0.1611,
    depth
  );
  gl_PointSize = clamp(a_size * u_pixelRatio * 2.2 / depth, 2.0, 18.0);
  if (u_pickMode == 1) gl_PointSize = min(gl_PointSize * 1.6, 24.0);
  if (gl_VertexID == u_selectedIndex) gl_PointSize = min(gl_PointSize * 1.8, 20.0);
  v_selected = gl_VertexID == u_selectedIndex ? 1 : 0;
  v_color = v_selected == 1 ? vec4(1.0) : a_color;
  v_clusterId = a_clusterId;
  v_id = uint(gl_VertexID) + 1u;
}
`;

const galaxyFragmentShader = `#version 300 es
precision highp float;
precision highp int;
in vec4 v_color;
flat in int v_clusterId;
flat in uint v_id;
flat in int v_selected;
uniform int u_activeCluster;
uniform int u_pickMode;
out vec4 outColor;
void main() {
  float radius = length(gl_PointCoord - vec2(0.5)) * 2.0;
  if (radius > 1.0) discard;
  if (u_pickMode == 1) {
    if (u_activeCluster != -2 && v_clusterId != u_activeCluster) discard;
    uint id = v_id;
    outColor = vec4(
      float(id & 255u) / 255.0,
      float((id >> 8u) & 255u) / 255.0,
      float((id >> 16u) & 255u) / 255.0,
      float((id >> 24u) & 255u) / 255.0
    );
    return;
  }
  float alpha = v_color.a;
  if (u_activeCluster != -2 && v_clusterId != u_activeCluster && v_selected == 0) alpha *= 0.09;
  float glow = exp(-radius * 4.2);
  float core = 1.0 - smoothstep(0.15, 1.0, radius);
  outColor = vec4(
    v_color.rgb * (0.72 + core * 1.1),
    alpha * (0.32 + glow * 0.68)
  );
}
`;

const GALAXY_MIN_DISTANCE = 0.35;
const GALAXY_MAX_DISTANCE = 8.5;
const galaxyCamera = {
  yaw: -0.5,
  pitch: 0.3,
  distance: 3.25,
  target: [0, 0, 0],
  orbit: true
};
let galaxyFlyFrame = 0;
let galaxyDragMode = null;
let galaxyTooltipPointIndex = -1;
const galaxyBuffers = {};
let galaxyGl = null;
let galaxyRendererUnavailable = false;
let galaxyRenderFailed = false;
let galaxyProgram = null;
let galaxyUniforms = null;
let galaxyPickingTarget = null;
let galaxyUploadedSnapshot = null;
let galaxyUploadedHighlightState = null;
let galaxyUploadedSelectionKey = null;
let galaxySelectedIndex = -1;
let galaxyAnimationFrame = 0;
let galaxyLastFrameTime = 0;
let galaxyPointer = null;
let galaxyLastHitIndex = -1;
let galaxyDragging = false;
let galaxyMovedDuringDrag = false;
let galaxyHoverFramePending = false;

function createGalaxyShader(gl, type, source) {
  const shader = gl.createShader(type);
  if (!shader) throw new Error('WebGL could not allocate a cluster shader.');
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const message = gl.getShaderInfoLog(shader) || 'Unknown shader compilation error.';
    gl.deleteShader(shader);
    throw new Error(`3D galaxy shader compilation failed: ${message}`);
  }
  return shader;
}

function initializeGalaxyRenderer() {
  if (galaxyGl) return true;
  if (galaxyRendererUnavailable || galaxyRenderFailed) return false;
  const canvas = elements.clusterCanvas;
  if (!canvas) return false;
  const gl = canvas.getContext('webgl2', { alpha: true, antialias: true, premultipliedAlpha: false });
  if (!gl) {
    galaxyRendererUnavailable = true;
    const ctx = canvas.getContext('2d');
    if (ctx) {
      ctx.fillStyle = '#a8a8b4';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('This browser does not support WebGL2.', canvas.width / 2, canvas.height / 2);
    }
    if (elements.galaxyRefreshState) elements.galaxyRefreshState.textContent = 'WEBGL2 UNAVAILABLE';
    return false;
  }

  const vertex = createGalaxyShader(gl, gl.VERTEX_SHADER, galaxyVertexShader);
  const fragment = createGalaxyShader(gl, gl.FRAGMENT_SHADER, galaxyFragmentShader);
  const program = gl.createProgram();
  if (!program) throw new Error('WebGL could not allocate the cluster program.');
  gl.attachShader(program, vertex);
  gl.attachShader(program, fragment);
  gl.linkProgram(program);
  gl.deleteShader(vertex);
  gl.deleteShader(fragment);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    const message = gl.getProgramInfoLog(program) || 'Unknown program link error.';
    gl.deleteProgram(program);
    throw new Error(`3D galaxy program linking failed: ${message}`);
  }

  galaxyGl = gl;
  galaxyProgram = program;
  galaxyUniforms = {
    yaw: gl.getUniformLocation(program, 'u_yaw'),
    pitch: gl.getUniformLocation(program, 'u_pitch'),
    distance: gl.getUniformLocation(program, 'u_distance'),
    target: gl.getUniformLocation(program, 'u_target'),
    aspect: gl.getUniformLocation(program, 'u_aspect'),
    pixelRatio: gl.getUniformLocation(program, 'u_pixelRatio'),
    selectedIndex: gl.getUniformLocation(program, 'u_selectedIndex'),
    activeCluster: gl.getUniformLocation(program, 'u_activeCluster'),
    pickMode: gl.getUniformLocation(program, 'u_pickMode')
  };
  for (const name of ['position', 'color', 'size', 'cluster']) {
    galaxyBuffers[name] = gl.createBuffer();
    if (!galaxyBuffers[name]) throw new Error(`WebGL could not allocate the ${name} buffer.`);
  }
  return true;
}

function parseGalaxyColor(value) {
  const match = /^#?([0-9a-f]{6})$/i.exec(value || '');
  if (!match) return [120, 160, 255];
  const hex = match[1];
  return [
    Number.parseInt(hex.slice(0, 2), 16),
    Number.parseInt(hex.slice(2, 4), 16),
    Number.parseInt(hex.slice(4, 6), 16)
  ];
}

function pointMatchesSelection(point) {
  return Boolean(point && state.selectedKey) &&
    state.selectedKey.tmdbId === point.tmdbId &&
    state.selectedKey.mediaType === point.mediaType;
}

function uploadGalaxyPoints() {
  const gl = galaxyGl;
  const snapshot = state.clusterSnapshot;
  if (!gl || !snapshot) return;
  const count = galaxyPointCount(snapshot);
  const cols = snapshot.columns;
  const selectionKey = state.selectedKey
    ? `${state.selectedKey.mediaType}:${state.selectedKey.tmdbId}`
    : '';
  if (galaxyUploadedSnapshot === snapshot && galaxyUploadedHighlightState === state.highlightUserLibrary) {
    if (galaxyUploadedSelectionKey !== selectionKey) {
      galaxySelectedIndex = -1;
      if (state.selectedKey) {
        const selIsTv = state.selectedKey.mediaType === 'tv' ? 1 : 0;
        const selId = state.selectedKey.tmdbId;
        for (let i = 0; i < count; i++) {
          if (cols) {
            if (cols.tmdbId[i] === selId && cols.mediaType[i] === selIsTv) {
              galaxySelectedIndex = i;
              break;
            }
          } else if (pointMatchesSelection(snapshot.points[i])) {
            galaxySelectedIndex = i;
            break;
          }
        }
      }
      galaxyUploadedSelectionKey = selectionKey;
    }
    return;
  }

  const positions = new Float32Array(count * 3);
  const colors = new Uint8Array(count * 4);
  const sizes = new Float32Array(count);
  const clusters = new Int32Array(count);
  const basePointSize = count > 100_000
    ? 2.4
    : count > 30_000
      ? 2.8
      : count > 10_000
        ? 3.4
        : count > 1_000
          ? 4.8
          : 8.0;
  galaxySelectedIndex = -1;

  for (let i = 0; i < count; i++) {
    let x, y, z, cid, ustate, mtype, tid;
    if (cols) {
      x = cols.x[i] || 0;
      y = cols.y[i] || 0;
      z = cols.z[i] || 0;
      cid = cols.clusterId[i];
      const ucode = cols.userState[i];
      ustate = ucode === 1 ? 'watched' : ucode === 2 ? 'watchlist' : null;
      mtype = cols.mediaType[i] === 1 ? 'tv' : 'movie';
      tid = cols.tmdbId[i];
    } else {
      const point = snapshot.points[i];
      x = Number(point.x) || 0;
      y = Number(point.y) || 0;
      z = Number(point.z) || 0;
      cid = Number(point.clusterId);
      ustate = point.userState;
      mtype = point.mediaType;
      tid = point.tmdbId;
    }

    positions[i * 3] = x;
    positions[i * 3 + 1] = y;
    positions[i * 3 + 2] = z;
    clusters[i] = Number(cid);

    let color;
    if (state.highlightUserLibrary && ustate === 'watched') color = [245, 197, 24];
    else if (state.highlightUserLibrary && ustate === 'watchlist') color = [229, 9, 20];
    else color = parseGalaxyColor(clusterColor(cid));
    colors.set([...color, ustate && state.highlightUserLibrary ? 255 : 218], i * 4);
    sizes[i] = ustate && state.highlightUserLibrary ? basePointSize * 1.45 : basePointSize;

    if (
      galaxySelectedIndex < 0 &&
      state.selectedKey &&
      state.selectedKey.tmdbId === tid &&
      state.selectedKey.mediaType === mtype
    ) {
      galaxySelectedIndex = i;
    }
  }

  const attributes = [
    ['position', positions, 0, 3, gl.FLOAT, false],
    ['color', colors, 1, 4, gl.UNSIGNED_BYTE, true],
    ['size', sizes, 2, 1, gl.FLOAT, false],
    ['cluster', clusters, 3, 1, gl.INT, false]
  ];
  for (const [name, data, location, attrCount, type, normalized] of attributes) {
    gl.bindBuffer(gl.ARRAY_BUFFER, galaxyBuffers[name]);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(location);
    if (name === 'cluster') gl.vertexAttribIPointer(location, attrCount, type, 0, 0);
    else gl.vertexAttribPointer(location, attrCount, type, normalized, 0, 0);
  }
  galaxyUploadedSnapshot = snapshot;
  galaxyUploadedHighlightState = state.highlightUserLibrary;
  galaxyUploadedSelectionKey = selectionKey;
  if (elements.galaxyPointCount) elements.galaxyPointCount.textContent = `${formatNumber(count)} TITLES`;
}

function ensureGalaxyPickingTarget() {
  const gl = galaxyGl;
  const canvas = elements.clusterCanvas;
  if (!gl || !canvas) return null;
  if (galaxyPickingTarget && galaxyPickingTarget.width === canvas.width && galaxyPickingTarget.height === canvas.height) {
    return galaxyPickingTarget;
  }
  if (galaxyPickingTarget) {
    gl.deleteTexture(galaxyPickingTarget.texture);
    gl.deleteRenderbuffer(galaxyPickingTarget.depth);
    gl.deleteFramebuffer(galaxyPickingTarget.framebuffer);
  }
  const framebuffer = gl.createFramebuffer();
  const texture = gl.createTexture();
  const depth = gl.createRenderbuffer();
  if (!framebuffer || !texture || !depth) throw new Error('WebGL could not allocate the picking buffer.');
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, canvas.width, canvas.height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
  gl.bindRenderbuffer(gl.RENDERBUFFER, depth);
  gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, canvas.width, canvas.height);
  gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
  gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depth);
  if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
    throw new Error('WebGL could not create the galaxy picking framebuffer.');
  }
  galaxyPickingTarget = { framebuffer, texture, depth, width: canvas.width, height: canvas.height };
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  return galaxyPickingTarget;
}

function galaxyActiveClusterId() {
  return state.activeGalaxyCluster === null ? -2 : Number(state.activeGalaxyCluster);
}

function drawGalaxyPass(pickMode = false) {
  const gl = galaxyGl;
  const canvas = elements.clusterCanvas;
  const snapshot = state.clusterSnapshot;
  if (!gl || !canvas) return;
  const rect = canvas.getBoundingClientRect();
  const pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
  const width = Math.max(1, Math.floor((rect.width || 900) * pixelRatio));
  const height = Math.max(1, Math.floor((rect.height || 540) * pixelRatio));
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
    galaxyPickingTarget = null;
  }

  gl.bindFramebuffer(gl.FRAMEBUFFER, pickMode ? ensureGalaxyPickingTarget()?.framebuffer || null : null);
  gl.viewport(0, 0, canvas.width, canvas.height);
  gl.clearColor(0, 0, 0, pickMode ? 0 : 1);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  const count = galaxyPointCount(snapshot);
  if (!count) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    return;
  }
  gl.useProgram(galaxyProgram);
  gl.uniform1f(galaxyUniforms.yaw, galaxyCamera.yaw);
  gl.uniform1f(galaxyUniforms.pitch, galaxyCamera.pitch);
  gl.uniform1f(galaxyUniforms.distance, galaxyCamera.distance);
  gl.uniform3f(
    galaxyUniforms.target,
    galaxyCamera.target[0],
    galaxyCamera.target[1],
    galaxyCamera.target[2]
  );
  gl.uniform1f(galaxyUniforms.aspect, canvas.width / canvas.height);
  gl.uniform1f(galaxyUniforms.pixelRatio, pixelRatio);
  gl.uniform1i(galaxyUniforms.selectedIndex, galaxySelectedIndex);
  gl.uniform1i(galaxyUniforms.activeCluster, galaxyActiveClusterId());
  gl.uniform1i(galaxyUniforms.pickMode, pickMode ? 1 : 0);
  gl.enable(gl.DEPTH_TEST);
  gl.depthFunc(gl.LEQUAL);
  if (pickMode) gl.disable(gl.BLEND);
  else {
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
  }
  gl.drawArrays(gl.POINTS, 0, count);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
}

function drawGalaxyCanvas() {
  try {
    if (!initializeGalaxyRenderer()) {
      if (galaxyRendererUnavailable && galaxyCamera.orbit) setGalaxyOrbit(false);
      return;
    }
    uploadGalaxyPoints();
    drawGalaxyPass(false);
  } catch (error) {
    galaxyRenderFailed = true;
    window.cancelAnimationFrame(galaxyAnimationFrame);
    galaxyCamera.orbit = false;
    if (elements.galaxyOrbitBtn) {
      elements.galaxyOrbitBtn.textContent = 'Orbit: off';
      elements.galaxyOrbitBtn.setAttribute('aria-pressed', 'false');
    }
    if (elements.galaxyRefreshState) elements.galaxyRefreshState.textContent = 'RENDERER ERROR';
    showNotice(error.message);
  }
}

function setGalaxyOrbit(enabled) {
  galaxyCamera.orbit = enabled;
  if (elements.galaxyOrbitBtn) {
    elements.galaxyOrbitBtn.textContent = `Orbit: ${enabled ? 'on' : 'off'}`;
    elements.galaxyOrbitBtn.setAttribute('aria-pressed', String(enabled));
  }
  window.cancelAnimationFrame(galaxyAnimationFrame);
  galaxyLastFrameTime = 0;
  if (enabled) {
    const animate = (time) => {
      if (!galaxyCamera.orbit) return;
      if (state.activeView === 'clusters' && (!galaxyLastFrameTime || time - galaxyLastFrameTime >= 33)) {
        if (galaxyLastFrameTime) galaxyCamera.yaw += Math.min(time - galaxyLastFrameTime, 50) * 0.000035;
        galaxyLastFrameTime = time;
        drawGalaxyCanvas();
      }
      galaxyAnimationFrame = window.requestAnimationFrame(animate);
    };
    galaxyAnimationFrame = window.requestAnimationFrame(animate);
  } else {
    drawGalaxyCanvas();
  }
}

function pickGalaxyPoint(clientX, clientY) {
  const gl = galaxyGl;
  const canvas = elements.clusterCanvas;
  const snapshot = state.clusterSnapshot;
  const count = galaxyPointCount(snapshot);
  if (!gl || !canvas || !count) return -1;
  uploadGalaxyPoints();
  const target = ensureGalaxyPickingTarget();
  drawGalaxyPass(true);
  const rect = canvas.getBoundingClientRect();
  const px = Math.max(0, Math.min(canvas.width - 1, Math.floor((clientX - rect.left) * canvas.width / rect.width)));
  const py = Math.max(0, Math.min(canvas.height - 1, canvas.height - 1 - Math.floor((clientY - rect.top) * canvas.height / rect.height)));
  const pixel = new Uint8Array(4);
  gl.bindFramebuffer(gl.FRAMEBUFFER, target.framebuffer);
  gl.readPixels(px, py, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  const id = pixel[0] + pixel[1] * 256 + pixel[2] * 65536 + pixel[3] * 16777216;
  return id > 0 && id <= count ? id - 1 : -1;
}

function cancelGalaxyFly() {
  if (galaxyFlyFrame) {
    window.cancelAnimationFrame(galaxyFlyFrame);
    galaxyFlyFrame = 0;
  }
}

function flyGalaxyTo(tx, ty, tz, targetDistance = 1.4, durationMs = 460) {
  cancelGalaxyFly();
  const startTarget = [...galaxyCamera.target];
  const startDist = galaxyCamera.distance;
  const clampedDist = Math.max(GALAXY_MIN_DISTANCE, Math.min(GALAXY_MAX_DISTANCE, targetDistance));
  const startTime = performance.now();

  const step = (now) => {
    const t = Math.min(1, (now - startTime) / durationMs);
    const ease = 1 - Math.pow(1 - t, 3);
    galaxyCamera.target = [
      startTarget[0] + (tx - startTarget[0]) * ease,
      startTarget[1] + (ty - startTarget[1]) * ease,
      startTarget[2] + (tz - startTarget[2]) * ease
    ];
    galaxyCamera.distance = startDist + (clampedDist - startDist) * ease;
    drawGalaxyCanvas();
    if (t < 1) {
      galaxyFlyFrame = window.requestAnimationFrame(step);
    } else {
      galaxyFlyFrame = 0;
    }
  };
  galaxyFlyFrame = window.requestAnimationFrame(step);
}

function flyGalaxyToCluster(clusterId) {
  if (clusterId === null || clusterId === undefined) {
    flyGalaxyTo(0, 0, 0, 3.25);
    return;
  }
  const cluster = (state.clusterSnapshot?.clusters || []).find(
    (c) => Number(c.clusterId) === Number(clusterId)
  );
  if (cluster && cluster.centroidX !== undefined) {
    flyGalaxyTo(
      Number(cluster.centroidX) || 0,
      Number(cluster.centroidY) || 0,
      Number(cluster.centroidZ) || 0,
      1.35
    );
  } else {
    drawGalaxyCanvas();
  }
}

function showGalaxyTooltip(pointIndex, clientX, clientY) {
  const tooltip = elements.galaxyTooltip;
  const canvas = elements.clusterCanvas;
  const point = getGalaxyPoint(pointIndex);
  if (!tooltip || !canvas || !point) {
    galaxyTooltipPointIndex = -1;
    if (tooltip) tooltip.hidden = true;
    return;
  }

  if (pointIndex !== galaxyTooltipPointIndex) {
    galaxyTooltipPointIndex = pointIndex;
    const posterWrap = node('div', 'galaxy-tooltip-poster-wrap');
    const appendPlaceholder = () => {
      posterWrap.replaceChildren(
        node('span', 'galaxy-tooltip-poster-empty', point.mediaType === 'tv' ? 'TV' : '▤')
      );
    };
    if (point.posterPath) {
      const img = document.createElement('img');
      img.className = 'galaxy-tooltip-poster';
      img.src = `${TMDB_IMAGE_BASE}/w92${point.posterPath}`;
      img.alt = '';
      img.addEventListener('error', appendPlaceholder);
      posterWrap.append(img);
    } else {
      appendPlaceholder();
    }

    const copy = node('div', 'galaxy-tooltip-copy');
    copy.append(
      node('strong', '', `${point.title} (${point.year || '—'})`),
      node(
        'small',
        '',
        `${point.mediaType.toUpperCase()} · WR ${point.weightedRating ? Number(point.weightedRating).toFixed(1) : '—'}${point.userState ? ` · ★ ${point.userState.toUpperCase()}` : ''}`
      ),
      node('small', 'galaxy-tooltip-cluster', point.clusterLabel)
    );
    tooltip.replaceChildren(posterWrap, copy);
  }

  const rect = canvas.getBoundingClientRect();
  const mx = clientX - rect.left;
  const my = clientY - rect.top;
  const tipWidth = 288;
  const tipHeight = 82;
  const left = mx + 16 + tipWidth > rect.width ? Math.max(8, mx - tipWidth - 12) : Math.max(8, mx + 14);
  const top = Math.min(rect.height - tipHeight - 8, Math.max(8, my - 36));
  tooltip.style.left = `${left}px`;
  tooltip.style.top = `${top}px`;
  tooltip.hidden = false;
}

function setupGalaxyInteractions() {
  const canvas = elements.clusterCanvas;
  if (!canvas) return;
  canvas.addEventListener('contextmenu', (event) => event.preventDefault());
  canvas.addEventListener('pointerdown', (event) => {
    if (event.button !== 0 && event.button !== 1 && event.button !== 2) return;
    cancelGalaxyFly();
    galaxyDragging = true;
    galaxyDragMode = (event.button === 2 || event.button === 1 || event.shiftKey) ? 'pan' : 'orbit';
    galaxyMovedDuringDrag = false;
    galaxyPointer = { x: event.clientX, y: event.clientY };
    canvas.setPointerCapture(event.pointerId);
    canvas.classList.add('is-dragging');
    setGalaxyOrbit(false);
  });
  canvas.addEventListener('pointermove', (event) => {
    if (galaxyDragging && galaxyPointer) {
      const dx = event.clientX - galaxyPointer.x;
      const dy = event.clientY - galaxyPointer.y;
      if (Math.abs(dx) + Math.abs(dy) > 2) galaxyMovedDuringDrag = true;
      galaxyPointer = { x: event.clientX, y: event.clientY };

      if (galaxyDragMode === 'pan') {
        const cy = Math.cos(galaxyCamera.yaw);
        const sy = Math.sin(galaxyCamera.yaw);
        const cp = Math.cos(galaxyCamera.pitch);
        const sp = Math.sin(galaxyCamera.pitch);
        const panScale = galaxyCamera.distance * 0.0014;
        const clamp = (v) => Math.max(-1.25, Math.min(1.25, v));
        // Move pivot opposite camera-right (dx) and along camera-up (dy)
        galaxyCamera.target[0] = clamp(
          galaxyCamera.target[0] - dx * panScale * cy + dy * panScale * sy * sp
        );
        galaxyCamera.target[1] = clamp(
          galaxyCamera.target[1] + dy * panScale * cp
        );
        galaxyCamera.target[2] = clamp(
          galaxyCamera.target[2] + dx * panScale * sy + dy * panScale * cy * sp
        );
      } else {
        galaxyCamera.yaw += dx * 0.006;
        galaxyCamera.pitch = Math.max(-1.35, Math.min(1.35, galaxyCamera.pitch + dy * 0.006));
      }

      drawGalaxyCanvas();
      galaxyTooltipPointIndex = -1;
      elements.galaxyTooltip.hidden = true;
      return;
    }
    galaxyPointer = { x: event.clientX, y: event.clientY };
    if (galaxyHoverFramePending) return;
    galaxyHoverFramePending = true;
    window.requestAnimationFrame(() => {
      galaxyHoverFramePending = false;
      if (!galaxyDragging && galaxyPointer) {
        galaxyLastHitIndex = pickGalaxyPoint(galaxyPointer.x, galaxyPointer.y);
        showGalaxyTooltip(galaxyLastHitIndex, galaxyPointer.x, galaxyPointer.y);
      }
    });
  });
  const finishDrag = () => {
    galaxyDragging = false;
    galaxyPointer = null;
    canvas.classList.remove('is-dragging');
  };
  canvas.addEventListener('pointerup', finishDrag);
  canvas.addEventListener('pointercancel', finishDrag);
  canvas.addEventListener('pointerleave', () => {
    if (!galaxyDragging) {
      galaxyPointer = null;
      galaxyLastHitIndex = -1;
      elements.galaxyTooltip.hidden = true;
    }
  });
  canvas.addEventListener('wheel', (event) => {
    event.preventDefault();
    const zoomFactor = Math.exp(event.deltaY * 0.0012);
    galaxyCamera.distance = Math.max(
      GALAXY_MIN_DISTANCE,
      Math.min(GALAXY_MAX_DISTANCE, galaxyCamera.distance * zoomFactor)
    );
    drawGalaxyCanvas();
  }, { passive: false });
  canvas.addEventListener('keydown', (event) => {
    let handled = true;
    if (event.key === 'ArrowLeft') galaxyCamera.yaw -= 0.12;
    else if (event.key === 'ArrowRight') galaxyCamera.yaw += 0.12;
    else if (event.key === 'ArrowUp') galaxyCamera.pitch = Math.max(-1.35, galaxyCamera.pitch - 0.12);
    else if (event.key === 'ArrowDown') galaxyCamera.pitch = Math.min(1.35, galaxyCamera.pitch + 0.12);
    else if (event.key === '+' || event.key === '=') {
      galaxyCamera.distance = Math.max(GALAXY_MIN_DISTANCE, galaxyCamera.distance * 0.88);
    } else if (event.key === '-' || event.key === '_') {
      galaxyCamera.distance = Math.min(GALAXY_MAX_DISTANCE, galaxyCamera.distance / 0.88);
    }
    else if (event.key === 'Home') {
      galaxyCamera.yaw = -0.5;
      galaxyCamera.pitch = 0.3;
      galaxyCamera.distance = 3.25;
    } else handled = false;
    if (handled) {
      event.preventDefault();
      setGalaxyOrbit(false);
    }
  });
  canvas.addEventListener('click', (event) => {
    if (galaxyMovedDuringDrag) {
      galaxyMovedDuringDrag = false;
      return;
    }
    if (galaxyDragging) return;
    const index = pickGalaxyPoint(event.clientX, event.clientY);
    const point = getGalaxyPoint(index);
    if (point) selectMedia(point.mediaType, point.tmdbId, point.title);
  });
  if (elements.galaxyOrbitBtn) {
    elements.galaxyOrbitBtn.addEventListener('click', () => setGalaxyOrbit(!galaxyCamera.orbit));
  }
  if (elements.galaxyResetBtn) {
    elements.galaxyResetBtn.addEventListener('click', () => {
      galaxyCamera.yaw = -0.5;
      galaxyCamera.pitch = 0.3;
      galaxyCamera.distance = 3.25;
      setGalaxyOrbit(true);
    });
  }
  window.addEventListener('resize', drawGalaxyCanvas);
  setGalaxyOrbit(galaxyCamera.orbit);
}

async function pollClusterStatus() {
  if (!state.clusterStatusTimer || !state.phase2ApiAvailable) return;
  try {
    const status = await requestJson('/api/clusters/status', { silent: true });
    state.clusterProjectionDirty = Boolean(status.projectionDirty);
    state.clusterProjectionRunning = Boolean(status.projectionRunning);
    if (elements.galaxyRefreshState) {
      elements.galaxyRefreshState.textContent = status.projectionRunning
        ? 'UPDATING CATALOG'
        : status.projectionDirty
          ? 'NEW DATA · CLICK RECOMPUTE'
          : 'COLUMNAR · GPU RENDERED';
    }
    if (!status.projectionRunning) {
      stopClusterStatusPolling();
      if (status.available) await loadClusters(false);
      else {
        if (elements.clusterMetaBadge) elements.clusterMetaBadge.textContent = 'No projection available';
        if (elements.galaxyRefreshState) elements.galaxyRefreshState.textContent = 'NO PROJECTION YET';
      }
    }
  } catch (error) {
    stopClusterStatusPolling();
    showNotice(`Could not check the 3D projection status: ${error.message}`);
  }
}

function startClusterStatusPolling() {
  if (state.clusterStatusTimer) return;
  state.clusterStatusTimer = window.setInterval(pollClusterStatus, 2500);
  pollClusterStatus();
}

function stopClusterStatusPolling() {
  if (!state.clusterStatusTimer) return;
  window.clearInterval(state.clusterStatusTimer);
  state.clusterStatusTimer = null;
}

async function triggerClusteringRun() {
  elements.runClusteringBtn.disabled = true;
  elements.runClusteringBtn.textContent = 'Computing clusters…';
  showNotice('');
  const algorithm = elements.clusterAlgoSelect?.value || 'hdbscan';
  const gran = Number(elements.clusterParamSelect?.value || 22);
  const nClusters = gran <= 14 ? 18 : gran >= 35 ? 10 : 14;

  setGalaxyLoader(
    true,
    `RUNNING ${algorithm.toUpperCase()} + 3D PROJECTION`,
    'Embedding and clustering all DS-eligible movies and TV titles in 3D…'
  );
  try {
    await requestJson('/api/clusters/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        algorithm,
        mediaFilter: 'all',
        minClusterSize: gran,
        nClusters,
        assignOutliers: true,
        dsOnly: true,
        maxItems: null
      }),
      busyLabel: 'Computing 3D clusters…'
    });
    state.activeGalaxyCluster = null;
    await Promise.all([
      loadClusters(false),
      loadOverview(true, true),
      loadMovies(),
      loadTables(),
      loadRecommenderView(),
      loadRunLogs(true)
    ]);
  } catch (error) {
    showNotice(error.message);
    loadRunLogs(true).catch(() => {});
  } finally {
    setGalaxyLoader(false);
    elements.runClusteringBtn.disabled = false;
    elements.runClusteringBtn.textContent = 'Recompute clusters ✦';
  }
}


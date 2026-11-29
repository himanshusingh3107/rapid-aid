const state = {
  role: 'citizen',
  hospitals: [],
  ambulances: [],
  requests: [],
  centerLat: 28.6315,
  centerLng: 77.2167,
  pickupLat: 28.6315,
  pickupLng: 77.2167,
  skipNextPickupClearOnReset: false,
  ignoreNextMoveEnd: false,
  discoverTimer: null,
  cachedRoute: null,
  routeFetchInFlightKey: null,
  socket: null,
  map: null,
  hospitalMarkers: {},
  ambulanceMarkers: {},
  pickupMarker: null,
  routeLine: null,
};

function deriveCenterFromHospitals(hospitals) {
  if (!hospitals || !hospitals.length) return { lat: 28.6315, lng: 77.2167 };
  const first = hospitals[0];
  return {
    lat: Number((first.lat - 0.0013).toFixed(6)),
    lng: Number((first.lng - 0.0028).toFixed(6)),
  };
}

function setMapViewSilently(lat, lng, zoom) {
  if (!state.map) return;
  state.ignoreNextMoveEnd = true;
  state.map.setView([lat, lng], zoom);
}

function showToast(message, isError = false) {
  const container = document.getElementById('toast-container');
  const toast = document.createElement('div');
  toast.className = `px-4 py-3 rounded-lg shadow-lg text-xs font-semibold text-white transition-opacity ${
    isError ? 'bg-[#dc2626]' : 'bg-[#0f172a]'
  }`;
  toast.textContent = message;
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = '0';
    setTimeout(() => toast.remove(), 300);
  }, 3500);
}

function switchRole(role) {
  state.role = role;
  document.querySelectorAll('.role-tab').forEach((btn) => {
    btn.classList.remove('bg-[#dc2626]', 'text-white', 'shadow-sm');
    btn.classList.add('text-slate-300', 'hover:text-white');
  });
  const activeBtn = document.getElementById(`tab-${role}`);
  activeBtn.classList.add('bg-[#dc2626]', 'text-white', 'shadow-sm');
  activeBtn.classList.remove('text-slate-300', 'hover:text-white');

  document.querySelectorAll('.role-panel').forEach((panel) => panel.classList.add('hidden'));
  document.getElementById(`panel-${role}`).classList.remove('hidden');
  document.getElementById('map-hint').classList.toggle('hidden', role !== 'citizen');
  renderAll();
}

function initMap() {
  state.map = L.map('map').setView([28.6315, 77.2167], 13);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; OpenStreetMap contributors',
  }).addTo(state.map);

  state.map.on('click', (event) => {
    if (state.role !== 'citizen') return;
    state.pickupLat = Number(event.latlng.lat.toFixed(6));
    state.pickupLng = Number(event.latlng.lng.toFixed(6));
    updatePickupPreviewMarker(event.latlng.lat, event.latlng.lng);
  });

  state.map.on('moveend', () => {
    if (state.ignoreNextMoveEnd) {
      state.ignoreNextMoveEnd = false;
      return;
    }
    clearTimeout(state.discoverTimer);
    state.discoverTimer = setTimeout(discoverHospitalsInViewport, 700);
  });
}

let lastBlockedScrollToastAt = 0;

async function discoverHospitalsInViewport() {
  if (!state.map) return;
  const hasActive = state.requests.some((r) => r.status !== 'ADMITTED');
  if (hasActive) {
    const now = Date.now();
    if (now - lastBlockedScrollToastAt > 8000) {
      lastBlockedScrollToastAt = now;
      showToast('Active SOS in progress — click Reset Demo or Move Grid to Map Pin to switch areas.');
    }
    return;
  }

  const bounds = state.map.getBounds();
  const center = state.map.getCenter();
  try {
    const res = await apiFetch('/api/hospitals/discover', {
      method: 'POST',
      body: JSON.stringify({
        south: bounds.getSouth(),
        west: bounds.getWest(),
        north: bounds.getNorth(),
        east: bounds.getEast(),
        center_lat: Number(center.lat.toFixed(6)),
        center_lng: Number(center.lng.toFixed(6)),
      }),
    });
    if (res.updated && res.state) {
      state.hospitals = res.state.hospitals || [];
      state.ambulances = res.state.ambulances || [];
      state.requests = res.state.requests || [];
      state.centerLat = Number(center.lat.toFixed(6));
      state.centerLng = Number(center.lng.toFixed(6));
      if (!state.pickupMarker) {
        state.pickupLat = state.centerLat;
        state.pickupLng = state.centerLng;
      }
      renderAll();
    }
  } catch (_err) {
    // Keep current hospitals if viewport discovery fails
  }
}

function updatePickupPreviewMarker(lat, lng) {
  const icon = L.divIcon({
    className: 'custom-sos-icon',
    html: '<div style="width:18px;height:18px;border-radius:9999px;background:#dc2626;border:3px solid #fff;box-shadow:0 0 0 4px rgba(220,38,38,0.35);"></div>',
    iconSize: [18, 18],
    iconAnchor: [9, 9],
  });
  if (state.pickupMarker) {
    state.pickupMarker.setLatLng([lat, lng]);
  } else {
    state.pickupMarker = L.marker([lat, lng], { icon }).addTo(state.map);
  }
  state.pickupMarker.bindPopup(`<b>SOS Pickup</b><br/>${lat.toFixed(4)}, ${lng.toFixed(4)}`);
}

function getActiveTrackedRequest() {
  if (state.role === 'emt') {
    const selectedId = getSelectedEmtId();
    if (selectedId) {
      const matched = state.requests.find((r) => r.id === selectedId);
      if (matched) return matched;
    }
  }
  return state.requests.find((r) => r.status !== 'ADMITTED') || state.requests[0] || null;
}

function syncMapLayers() {
  if (!state.map) return;

  const activeRequest = getActiveTrackedRequest();
  const activeHospitalIds = new Set(state.hospitals.map((h) => h.id));
  Object.keys(state.hospitalMarkers).forEach((idStr) => {
    const id = Number(idStr);
    if (!activeHospitalIds.has(id)) {
      state.map.removeLayer(state.hospitalMarkers[id]);
      delete state.hospitalMarkers[id];
    }
  });

  state.hospitals.forEach((h) => {
    const bg = h.icu_beds > 0 ? '#059669' : '#64748b';
    const icon = L.divIcon({
      className: 'custom-hospital-icon',
      html: `<div style="width:26px;height:26px;border-radius:6px;background:${bg};color:#fff;font-weight:800;font-size:14px;display:flex;align-items:center;justify-content:center;border:2px solid #fff;box-shadow:0 2px 6px rgba(0,0,0,0.3);">H</div>`,
      iconSize: [26, 26],
      iconAnchor: [13, 13],
    });
    const popup = `<div style="min-width:170px"><strong>${h.name}</strong> <span style="font-size:11px;color:#475569">(${h.type})</span><br/>ICU Beds: <b>${h.icu_beds}</b> | General: <b>${h.general_beds}</b><br/>Ventilators: <b>${h.ventilators}</b><br/>Specialists: <span style="font-size:11px">${h.specialists.join(', ')}</span></div>`;
    if (state.hospitalMarkers[h.id]) {
      state.hospitalMarkers[h.id].setLatLng([h.lat, h.lng]).setIcon(icon).setPopupContent(popup);
    } else {
      state.hospitalMarkers[h.id] = L.marker([h.lat, h.lng], { icon }).addTo(state.map).bindPopup(popup);
    }
  });

  state.ambulances.forEach((amb) => {
    const bg = amb.status !== 'AVAILABLE' ? '#dc2626' : '#2563eb';
    const isTracked = activeRequest && activeRequest.ambulance_id === amb.id;
    const ring = isTracked ? '0 0 0 3px #0f172a, 0 2px 6px rgba(0,0,0,0.4)' : '0 2px 6px rgba(0,0,0,0.3)';
    const icon = L.divIcon({
      className: 'custom-amb-icon',
      html: `<div style="padding:2px 6px;border-radius:9999px;background:${bg};color:#fff;font-weight:700;font-size:10px;border:2px solid #fff;box-shadow:${ring};white-space:nowrap;">${amb.type}</div>`,
      iconSize: [38, 22],
      iconAnchor: [19, 11],
    });
    const popup = `<b>${amb.vehicle_no}</b> (${amb.type})<br/>Status: ${amb.status}`;
    if (state.ambulanceMarkers[amb.id]) {
      state.ambulanceMarkers[amb.id].setLatLng([amb.lat, amb.lng]).setIcon(icon).setPopupContent(popup);
    } else {
      state.ambulanceMarkers[amb.id] = L.marker([amb.lat, amb.lng], { icon }).addTo(state.map).bindPopup(popup);
    }
  });

  if (state.routeLine) {
    state.map.removeLayer(state.routeLine);
    state.routeLine = null;
  }
  if (activeRequest && activeRequest.status !== 'ADMITTED') {
    updatePickupPreviewMarker(activeRequest.pickup_lat, activeRequest.pickup_lng);
    const routeKey = `${activeRequest.id}:${activeRequest.status}:${activeRequest.ambulance_id}`;
    if (state.cachedRoute && state.cachedRoute.key === routeKey && state.cachedRoute.coordinates.length >= 2) {
      state.routeLine = L.polyline(state.cachedRoute.coordinates, {
        color: '#dc2626',
        weight: 4.5,
        dashArray: state.cachedRoute.isRoadRoute ? null : '7, 6',
        opacity: 0.9,
      }).addTo(state.map);
    } else {
      loadExactRoadRoute(activeRequest.id, routeKey);
    }
  }
}

async function loadExactRoadRoute(requestId, routeKey) {
  if (state.routeFetchInFlightKey === routeKey) return;
  state.routeFetchInFlightKey = routeKey;
  try {
    const data = await apiFetch(`/api/requests/${requestId}/route`);
    if (data.coordinates && data.coordinates.length >= 2) {
      state.cachedRoute = { key: routeKey, coordinates: data.coordinates, isRoadRoute: Boolean(data.is_road_route) };
      syncMapLayers();
    }
  } catch (_err) {
    // Fallback ignored
  } finally {
    if (state.routeFetchInFlightKey === routeKey) state.routeFetchInFlightKey = null;
  }
}

async function renderAll() {
  syncMapLayers();
  const select = document.getElementById('emt-request-select');
  const selectedId = select && select.value ? `?selected_request_id=${encodeURIComponent(select.value)}` : '';
  try {
    const panels = await apiFetch(`/api/ui/panels${selectedId}`);
    document.getElementById('kpi-icu').textContent = panels.kpis.icu;
    document.getElementById('kpi-vents').textContent = panels.kpis.vents;
    document.getElementById('kpi-ambs').textContent = panels.kpis.ambs;
    document.getElementById('kpi-active').textContent = panels.kpis.active;
    document.getElementById('citizen-tracking-body').innerHTML = panels.citizen_tracking_html;
    document.getElementById('emt-dispatch-details').innerHTML = panels.emt_details_html;
    document.getElementById('er-incoming-list').innerHTML = panels.er_incoming_html;
    document.getElementById('hospital-cards').innerHTML = panels.hospital_cards_html;

    if (panels.has_requests) {
      select.innerHTML = panels.request_options
        .map((opt) => `<option value="${opt.id}">${opt.label}</option>`)
        .join('');
      if (panels.selected_emt_id) select.value = String(panels.selected_emt_id);
      document.getElementById('emt-controls').classList.remove('hidden');
    } else {
      select.innerHTML = '<option value="">No Dispatches</option>';
      document.getElementById('emt-controls').classList.add('hidden');
    }
  } catch (_err) {
    // Keep existing DOM if partial refresh fails
  }
}

function upsertById(collection, item, prepend = false) {
  const idx = collection.findIndex((existing) => existing.id === item.id);
  if (idx >= 0) collection[idx] = item;
  else if (prepend) collection.unshift(item);
  else collection.push(item);
}

function connectWebSocket() {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const socket = new WebSocket(`${protocol}//${window.location.host}/ws`);
  state.socket = socket;

  socket.onopen = () => {
    document.getElementById('ws-dot').className = 'w-2.5 h-2.5 rounded-full bg-emerald-400';
    document.getElementById('ws-label').textContent = 'Live Sync';
  };
  socket.onclose = () => {
    document.getElementById('ws-dot').className = 'w-2.5 h-2.5 rounded-full bg-red-500';
    document.getElementById('ws-label').textContent = 'Reconnecting...';
    setTimeout(connectWebSocket, 2000);
  };
  socket.onmessage = (event) => {
    const { event: eventType, payload } = JSON.parse(event.data);
    if (eventType === 'state_sync' || eventType === 'demo_reset') {
      state.hospitals = payload.hospitals || [];
      state.ambulances = payload.ambulances || [];
      state.requests = payload.requests || [];
      if (eventType === 'demo_reset') {
        state.cachedRoute = null;
        state.routeFetchInFlightKey = null;
        const center = deriveCenterFromHospitals(state.hospitals);
        state.centerLat = center.lat;
        state.centerLng = center.lng;
        state.pickupLat = center.lat;
        state.pickupLng = center.lng;
        setMapViewSilently(center.lat, center.lng, 13);
        if (state.skipNextPickupClearOnReset) {
          if (state.map) updatePickupPreviewMarker(center.lat, center.lng);
        } else if (state.pickupMarker && state.map) {
          state.map.removeLayer(state.pickupMarker);
          state.pickupMarker = null;
        }
        state.skipNextPickupClearOnReset = false;
        showToast(`Demo grid centered at ${center.lat.toFixed(4)}, ${center.lng.toFixed(4)}.`);
      }
    } else if (eventType === 'sos_created') {
      state.cachedRoute = null;
      state.routeFetchInFlightKey = null;
      upsertById(state.requests, payload, true);
      showToast(`SOS #${payload.id} dispatched! ETA ${payload.eta_minutes}m`);
    } else if (eventType === 'vitals_updated' || eventType === 'status_updated') {
      upsertById(state.requests, payload, true);
    } else if (eventType === 'hospital_updated') {
      upsertById(state.hospitals, payload);
    } else if (eventType === 'ambulance_moved') {
      upsertById(state.ambulances, payload);
    } else if (eventType === 'hospital_arriving_soon') {
      showToast(
        `ARRIVING SOON: ${payload.vehicle_no} -> ${payload.hospital_name} (${payload.distance_km} km, ETA ${payload.eta_minutes}m)`,
        true
      );
    }
    renderAll();
  };
}

async function apiFetch(url, options = {}) {
  const headers = options.body
    ? { 'Content-Type': 'application/json', ...(options.headers || {}) }
    : { ...(options.headers || {}) };
  const response = await fetch(url, { ...options, headers });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || 'Request failed');
  return data;
}

async function submitSos(event) {
  event.preventDefault();
  try {
    const hasActive = state.requests.some((r) => r.status !== 'ADMITTED');
    const isFarFromGrid =
      !state.hospitals.length ||
      state.hospitals.every(
        (h) => Math.abs(h.lat - state.pickupLat) > 0.15 || Math.abs(h.lng - state.pickupLng) > 0.15
      );
    if (!hasActive && isFarFromGrid) {
      await discoverHospitalsInViewport();
    }

    await apiFetch('/api/sos', {
      method: 'POST',
      body: JSON.stringify({
        emergency_type: document.getElementById('sos-type').value,
        severity: document.getElementById('sos-severity').value,
        pickup_lat: state.pickupLat,
        pickup_lng: state.pickupLng,
      }),
    });
  } catch (err) {
    showToast(err.message, true);
  }
}

function getSelectedEmtId() {
  const select = document.getElementById('emt-request-select');
  return select && select.value ? Number(select.value) : null;
}

async function startSimulation() {
  const id = getSelectedEmtId();
  if (!id) return;
  try {
    const res = await apiFetch(`/api/requests/${id}/simulate`, { method: 'POST' });
    showToast(res.message);
  } catch (err) {
    showToast(err.message, true);
  }
}

async function updateRequestStatus(nextStatus) {
  const id = getSelectedEmtId();
  if (!id) return;
  try {
    await apiFetch(`/api/requests/${id}/status`, {
      method: 'POST',
      body: JSON.stringify({ status: nextStatus }),
    });
    showToast(`Status updated to ${nextStatus}`);
  } catch (err) {
    showToast(err.message, true);
  }
}

async function upgradeToAls() {
  const id = getSelectedEmtId();
  if (!id) return;
  try {
    await apiFetch(`/api/requests/${id}/upgrade-als`, { method: 'POST' });
    state.cachedRoute = null;
    state.routeFetchInFlightKey = null;
    showToast(`Request #${id} upgraded to nearest ALS ambulance.`);
  } catch (err) {
    showToast(err.message, true);
  }
}

function fillCriticalVitals() {
  document.getElementById('vital-bp').value = '86/54';
  document.getElementById('vital-pulse').value = '134';
  document.getElementById('vital-spo2').value = '86';
  document.getElementById('vital-gcs').value = '10';
  document.getElementById('vital-notes').value = 'Acute chest pain, diaphoresis, O2 10L/min NRB';
}

async function submitVitals(event) {
  event.preventDefault();
  const id = getSelectedEmtId();
  if (!id) return showToast('No active emergency request selected.', true);
  try {
    await apiFetch(`/api/requests/${id}/vitals`, {
      method: 'POST',
      body: JSON.stringify({
        bp: document.getElementById('vital-bp').value,
        pulse: parseInt(document.getElementById('vital-pulse').value, 10),
        spo2: parseInt(document.getElementById('vital-spo2').value, 10),
        gcs: parseInt(document.getElementById('vital-gcs').value, 10),
        notes: document.getElementById('vital-notes').value,
      }),
    });
    showToast(`Vitals transmitted to ER for Request #${id}`);
  } catch (err) {
    showToast(err.message, true);
  }
}

async function adjustBeds(hospitalId, icuDelta, ventDelta) {
  try {
    await apiFetch(`/api/hospitals/${hospitalId}/beds`, {
      method: 'PATCH',
      body: JSON.stringify({ icu_beds_delta: icuDelta, ventilators_delta: ventDelta }),
    });
  } catch (err) {
    showToast(err.message, true);
  }
}

async function recenterGrid(lat, lng, showPickupPin = true) {
  state.centerLat = lat;
  state.centerLng = lng;
  state.pickupLat = lat;
  state.pickupLng = lng;
  state.skipNextPickupClearOnReset = showPickupPin;
  try {
    const res = await apiFetch('/api/reset', {
      method: 'POST',
      body: JSON.stringify({ center_lat: lat, center_lng: lng }),
    });
    if (!state.socket || state.socket.readyState !== WebSocket.OPEN) {
      state.hospitals = res.state.hospitals || [];
      state.ambulances = res.state.ambulances || [];
      state.requests = res.state.requests || [];
      state.skipNextPickupClearOnReset = false;
      renderAll();
      showToast(res.message);
    }
    setMapViewSilently(lat, lng, 14);
    if (showPickupPin) updatePickupPreviewMarker(lat, lng);
  } catch (err) {
    state.skipNextPickupClearOnReset = false;
    showToast(err.message, true);
  }
}

function useCurrentLocation() {
  if (!navigator.geolocation) return showToast('Geolocation is not supported by this browser.', true);
  const btn = document.getElementById('btn-locate-me');
  const originalLabel = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Locating...';

  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      await recenterGrid(Number(pos.coords.latitude.toFixed(6)), Number(pos.coords.longitude.toFixed(6)), true);
      btn.disabled = false;
      btn.textContent = originalLabel;
    },
    (err) => {
      btn.disabled = false;
      btn.textContent = originalLabel;
      showToast(
        err.code === 1
          ? 'Location permission denied. Allow access in Chrome/Edge or pan/click on the map.'
          : 'Location unavailable. Pan or click on the map to set pickup.',
        true
      );
    },
    { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 }
  );
}

async function recenterGridFromPickup() {
  await recenterGrid(state.pickupLat, state.pickupLng, true);
}

async function resetDemo() {
  try {
    state.skipNextPickupClearOnReset = false;
    const res = await apiFetch('/api/reset', {
      method: 'POST',
      body: JSON.stringify({ center_lat: state.centerLat, center_lng: state.centerLng }),
    });
    if (!state.socket || state.socket.readyState !== WebSocket.OPEN) {
      state.hospitals = res.state.hospitals || [];
      state.ambulances = res.state.ambulances || [];
      state.requests = res.state.requests || [];
      if (state.pickupMarker && state.map) {
        state.map.removeLayer(state.pickupMarker);
        state.pickupMarker = null;
      }
      renderAll();
      showToast(res.message);
    }
  } catch (err) {
    showToast(err.message, true);
  }
}

window.addEventListener('DOMContentLoaded', async () => {
  initMap();
  switchRole('citizen');
  try {
    const initial = await apiFetch('/api/state');
    state.hospitals = initial.hospitals;
    state.ambulances = initial.ambulances;
    state.requests = initial.requests;
    const center = deriveCenterFromHospitals(state.hospitals);
    state.centerLat = center.lat;
    state.centerLng = center.lng;
    state.pickupLat = center.lat;
    state.pickupLng = center.lng;
    setMapViewSilently(center.lat, center.lng, 13);
    renderAll();
  } catch (_err) {
    showToast('Failed to load initial state', true);
  }
  connectWebSocket();
});

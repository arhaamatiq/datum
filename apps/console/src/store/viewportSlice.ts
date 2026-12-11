import { createSlice, PayloadAction } from "@reduxjs/toolkit";

export type ViewportMode = "overlay_diff" | "side_by_side" | "wireframe" | "after_only";
export type CameraPreset = "iso" | "front" | "top" | "right";

export interface ViewportState {
  mode: ViewportMode;
  explodedFactor: number;
  clipPlaneEnabled: boolean;
  clipPlaneOffset: number;
  cameraPreset: CameraPreset;
  cameraTriggerSeq: number;
  showInterference: boolean;
  showGrid: boolean;
}

const initialState: ViewportState = {
  mode: "overlay_diff",
  explodedFactor: 0,
  clipPlaneEnabled: false,
  clipPlaneOffset: 0,
  cameraPreset: "iso",
  cameraTriggerSeq: 0,
  showInterference: true,
  showGrid: true,
};

const viewportSlice = createSlice({
  name: "viewport",
  initialState,
  reducers: {
    setViewportMode(state, action: PayloadAction<ViewportMode>) {
      state.mode = action.payload;
    },
    setExplodedFactor(state, action: PayloadAction<number>) {
      state.explodedFactor = Math.max(0, Math.min(1, action.payload));
    },
    toggleClipPlane(state) {
      state.clipPlaneEnabled = !state.clipPlaneEnabled;
    },
    setClipPlaneOffset(state, action: PayloadAction<number>) {
      state.clipPlaneOffset = Math.max(-1, Math.min(1, action.payload));
    },
    setCameraPreset(state, action: PayloadAction<CameraPreset>) {
      state.cameraPreset = action.payload;
      state.cameraTriggerSeq += 1;
    },
    toggleInterferenceHighlight(state) {
      state.showInterference = !state.showInterference;
    },
    toggleGrid(state) {
      state.showGrid = !state.showGrid;
    },
    resetViewport() {
      return { ...initialState, cameraTriggerSeq: 1 };
    },
  },
});

export const {
  setViewportMode,
  setExplodedFactor,
  toggleClipPlane,
  setClipPlaneOffset,
  setCameraPreset,
  toggleInterferenceHighlight,
  toggleGrid,
  resetViewport,
} = viewportSlice.actions;

export default viewportSlice.reducer;

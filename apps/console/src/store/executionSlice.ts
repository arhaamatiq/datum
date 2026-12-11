import { createSlice, PayloadAction } from "@reduxjs/toolkit";

export type ConnectionStatus = "connected" | "reconnecting" | "disconnected";

export interface LiveStreamEvent {
  id: number;
  event_type: string;
  aggregate_id: string;
  payload_json: Record<string, unknown>;
  created_at: string;
}

export interface WorkerLaneState {
  workerId: string;
  subgraph: string;
  status: "queued" | "running" | "repairing" | "completed" | "blocked" | "unavailable";
  progress: number;
  currentOp: string;
  conflictsRepaired: number;
  updatedAt: string;
}

export interface ExecutionState {
  connectionStatus: ConnectionStatus;
  reconnectCount: number;
  backoffMs: number;
  lastEventId: number;
  events: LiveStreamEvent[];
  activeRunId: string | null;
  workerLanes: WorkerLaneState[];
}

const MAX_EVENTS = 100;

const initialState: ExecutionState = {
  connectionStatus: "disconnected",
  reconnectCount: 0,
  backoffMs: 1000,
  lastEventId: 0,
  events: [],
  activeRunId: null,
  workerLanes: [],
};

const executionSlice = createSlice({
  name: "execution",
  initialState,
  reducers: {
    setConnectionStatus(state, action: PayloadAction<ConnectionStatus>) {
      state.connectionStatus = action.payload;
      if (action.payload === "connected") {
        state.backoffMs = 1000;
      }
    },
    recordReconnectAttempt(state, action: PayloadAction<{ backoffMs: number }>) {
      state.connectionStatus = "reconnecting";
      state.reconnectCount += 1;
      state.backoffMs = action.payload.backoffMs;
    },
    pushStreamEvent(state, action: PayloadAction<LiveStreamEvent>) {
      const ev = action.payload;
      if (ev.id > state.lastEventId) {
        state.lastEventId = ev.id;
      }
      // Deduplicate by monotonic outbox ID
      if (!state.events.some((existing) => existing.id === ev.id)) {
        state.events.unshift(ev);
        if (state.events.length > MAX_EVENTS) {
          state.events.length = MAX_EVENTS;
        }
      }

      const payload = ev.payload_json ?? {};
      if (ev.event_type === "execution.started") {
        const runId = String(payload.execution_run_id ?? "");
        const count = Number(payload.agent_count ?? 1);
        state.activeRunId = runId || null;
        state.workerLanes = Array.from({ length: Math.max(1, count) }, (_, idx) => ({
          workerId: `worker-${idx + 1}`,
          subgraph: count > 1 ? `subgraph-${idx + 1}` : "assembly-full",
          status: "running",
          progress: 25,
          currentOp: `Initialized on ${String(payload.backend ?? "opencascade")}`,
          conflictsRepaired: 0,
          updatedAt: ev.created_at,
        }));
      } else if (ev.event_type === "execution.worker_update") {
        const wid = String(payload.worker_id ?? "worker-1");
        const existing = state.workerLanes.find((l) => l.workerId === wid);
        const laneUpdate: WorkerLaneState = {
          workerId: wid,
          subgraph: String(payload.subgraph ?? existing?.subgraph ?? wid),
          status: (payload.status as WorkerLaneState["status"]) ?? "completed",
          progress: Number(payload.progress ?? 100),
          currentOp: String(
            payload.current_op ?? `B-Rep rebuild verified (${String(payload.backend ?? "occt")})`
          ),
          conflictsRepaired: Number(payload.conflicts_repaired ?? 0),
          updatedAt: ev.created_at,
        };
        if (existing) {
          Object.assign(existing, laneUpdate);
        } else {
          state.workerLanes.push(laneUpdate);
        }
      } else if (ev.event_type === "revision.staged") {
        for (const lane of state.workerLanes) {
          lane.status = "completed";
          lane.progress = 100;
        }
      } else if (ev.event_type === "execution.runner_unavailable") {
        const count = Number(payload.agent_count ?? 1);
        const errMsg = String(
          payload.error ?? "CAD runner unavailable — no geometry executed"
        );
        state.activeRunId = String(payload.execution_run_id ?? "") || null;
        state.workerLanes = Array.from({ length: Math.max(1, count) }, (_, idx) => ({
          workerId: `worker-${idx + 1}`,
          subgraph: count > 1 ? `subgraph-${idx + 1}` : "assembly-full",
          status: "unavailable",
          progress: 0,
          currentOp: errMsg,
          conflictsRepaired: 0,
          updatedAt: ev.created_at,
        }));
      }
    },
    seedWorkerLanes(state, action: PayloadAction<WorkerLaneState[]>) {
      state.workerLanes = action.payload;
    },
    clearEvents(state) {
      state.events = [];
    },
  },
});

export const {
  setConnectionStatus,
  recordReconnectAttempt,
  pushStreamEvent,
  seedWorkerLanes,
  clearEvents,
} = executionSlice.actions;

export default executionSlice.reducer;

import { createSlice, PayloadAction } from "@reduxjs/toolkit";
import type { UserRole } from "@/lib/auth";

export interface ReviewChecklist {
  geometryVerified: boolean;
  clearancesChecked: boolean;
  protectedDimsIntact: boolean;
  auditChainValid: boolean;
}

export interface ReviewState {
  activeAssemblyId: string | null;
  baseRevisionId: string | null;
  candidateRevisionId: string | null;
  highlightedComponentKey: string | null;
  highlightedParamName: string | null;
  onlyChangedParams: boolean;
  onlyProtectedParams: boolean;
  onlyFailedChecks: boolean;
  auditVerdictFilter: "all" | "allow" | "block" | "escalate";
  queueStatusFilter: "all" | "staged" | "pending_review" | "rework_requested";
  queueSearch: string;
  checklist: ReviewChecklist;
  reviewerComment: string;
  sessionUser: string;
  sessionRole: UserRole;
  sessionToken: string | null;
}

const initialState: ReviewState = {
  activeAssemblyId: null,
  baseRevisionId: null,
  candidateRevisionId: null,
  highlightedComponentKey: null,
  highlightedParamName: null,
  onlyChangedParams: false,
  onlyProtectedParams: false,
  onlyFailedChecks: false,
  auditVerdictFilter: "all",
  queueStatusFilter: "all",
  queueSearch: "",
  checklist: {
    geometryVerified: false,
    clearancesChecked: false,
    protectedDimsIntact: false,
    auditChainValid: false,
  },
  reviewerComment: "",
  sessionUser: "a.vance@datum.eng",
  sessionRole: "reviewer",
  sessionToken: null,
};

const reviewSlice = createSlice({
  name: "review",
  initialState,
  reducers: {
    setActiveAssembly(state, action: PayloadAction<string | null>) {
      if (state.activeAssemblyId !== action.payload) {
        state.activeAssemblyId = action.payload;
        state.highlightedComponentKey = null;
        state.highlightedParamName = null;
        state.reviewerComment = "";
        state.checklist = {
          geometryVerified: false,
          clearancesChecked: false,
          protectedDimsIntact: false,
          auditChainValid: false,
        };
      }
    },
    setRevisionPair(
      state,
      action: PayloadAction<{ baseId: string | null; candidateId: string | null }>
    ) {
      state.baseRevisionId = action.payload.baseId;
      state.candidateRevisionId = action.payload.candidateId;
    },
    setHighlightedComponent(state, action: PayloadAction<string | null>) {
      state.highlightedComponentKey = action.payload;
    },
    setHighlightedParam(state, action: PayloadAction<string | null>) {
      state.highlightedParamName = action.payload;
    },
    toggleOnlyChangedParams(state) {
      state.onlyChangedParams = !state.onlyChangedParams;
    },
    toggleOnlyProtectedParams(state) {
      state.onlyProtectedParams = !state.onlyProtectedParams;
    },
    toggleOnlyFailedChecks(state) {
      state.onlyFailedChecks = !state.onlyFailedChecks;
    },
    setAuditVerdictFilter(
      state,
      action: PayloadAction<"all" | "allow" | "block" | "escalate">
    ) {
      state.auditVerdictFilter = action.payload;
    },
    setQueueStatusFilter(
      state,
      action: PayloadAction<"all" | "staged" | "pending_review" | "rework_requested">
    ) {
      state.queueStatusFilter = action.payload;
    },
    setQueueSearch(state, action: PayloadAction<string>) {
      state.queueSearch = action.payload;
    },
    toggleChecklistItem(state, action: PayloadAction<keyof ReviewChecklist>) {
      const k = action.payload;
      state.checklist[k] = !state.checklist[k];
    },
    setChecklistItem(
      state,
      action: PayloadAction<{ key: keyof ReviewChecklist; value: boolean }>
    ) {
      state.checklist[action.payload.key] = action.payload.value;
    },
    resetChecklist(state) {
      state.checklist = {
        geometryVerified: false,
        clearancesChecked: false,
        protectedDimsIntact: false,
        auditChainValid: false,
      };
      state.reviewerComment = "";
    },
    setReviewerComment(state, action: PayloadAction<string>) {
      state.reviewerComment = action.payload;
    },
    setSession(
      state,
      action: PayloadAction<{ user: string; role: UserRole; token: string | null }>
    ) {
      state.sessionUser = action.payload.user;
      state.sessionRole = action.payload.role;
      state.sessionToken = action.payload.token;
    },
  },
});

export const {
  setActiveAssembly,
  setRevisionPair,
  setHighlightedComponent,
  setHighlightedParam,
  toggleOnlyChangedParams,
  toggleOnlyProtectedParams,
  toggleOnlyFailedChecks,
  setAuditVerdictFilter,
  setQueueStatusFilter,
  setQueueSearch,
  toggleChecklistItem,
  setChecklistItem,
  resetChecklist,
  setReviewerComment,
  setSession,
} = reviewSlice.actions;

export default reviewSlice.reducer;

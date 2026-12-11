import { configureStore } from "@reduxjs/toolkit";
import reviewReducer from "./reviewSlice";
import viewportReducer from "./viewportSlice";
import executionReducer from "./executionSlice";

export function makeStore() {
  return configureStore({
    reducer: {
      review: reviewReducer,
      viewport: viewportReducer,
      execution: executionReducer,
    },
  });
}

export type AppStore = ReturnType<typeof makeStore>;
export type RootState = ReturnType<AppStore["getState"]>;
export type AppDispatch = AppStore["dispatch"];

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const startup = vi.hoisted(() => ({ starting: false, failed: vi.fn() }));
vi.mock("./startupBridge", () => ({ isStarting: () => startup.starting, startupFailed: startup.failed }));
import { AppErrorBoundary } from "./AppErrorBoundary";

const reported = vi.fn();
let boundary: AppErrorBoundary;
function mount() {
  boundary = new AppErrorBoundary({ children: "interface", onUnexpectedError: reported });
  boundary.setState = partial => { boundary.state = { ...boundary.state, ...partial as object }; };
  boundary.componentDidMount();
}
const dispatch = (type: string, detail: object) => window.dispatchEvent(Object.assign(new Event(type), detail));
const failedListener = () => dispatch("error", { error: new Error("listener failed") });
const rejectedPromise = () => dispatch("unhandledrejection", { reason: new Error("request failed") });

beforeEach(() => { vi.stubGlobal("window", new EventTarget()); startup.starting = false; mount(); });
afterEach(() => { boundary.componentWillUnmount(); vi.unstubAllGlobals(); vi.clearAllMocks(); });

describe("application error boundary", () => {
  it.each([["listener", failedListener], ["promise", rejectedPromise]])("keeps the interface when a %s fails after startup", (_source, fail) => {
    fail();
    expect(boundary.render()).toBe("interface");
    expect(reported).toHaveBeenCalledOnce();
    expect(startup.failed).not.toHaveBeenCalled();
  });

  it.each([["listener", failedListener, "javascript_error"], ["promise", rejectedPromise, "unhandled_rejection"]])("offers recovery when a %s fails during startup", (_source, fail, kind) => {
    startup.starting = true;
    fail();
    expect(boundary.state).toMatchObject({ failed: true, kind });
    expect(boundary.render()).not.toBe("interface");
    expect(startup.failed).toHaveBeenCalledOnce();
    expect(reported).not.toHaveBeenCalled();
  });

  it.each([false, true])("ignores browser notices without an exception (starting: %s)", starting => {
    startup.starting = starting;
    dispatch("error", { error: null, message: "ResizeObserver loop completed with undelivered notifications." });
    expect(boundary.render()).toBe("interface");
    expect(startup.failed).not.toHaveBeenCalled();
    expect(reported).not.toHaveBeenCalled();
  });

  it("always offers recovery when React cannot render the interface", () => {
    boundary.state = { ...boundary.state, ...AppErrorBoundary.getDerivedStateFromError() } as typeof boundary.state;
    boundary.componentDidCatch();
    expect(boundary.state).toMatchObject({ failed: true, kind: "react_render" });
    expect(boundary.render()).not.toBe("interface");
    expect(startup.failed).toHaveBeenCalledOnce();
  });
});

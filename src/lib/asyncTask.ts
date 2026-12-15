import { computed, ref } from "vue";

export interface ActiveAsyncTask {
  id: number;
  key: string;
  label: string;
  subLabel: string | null;
  /** 0..100 when estimable, null for indeterminate progress animation */
  progress: number | null;
  startedAt: number;
  elapsedMs: number;
  delayMs: number;
}

export interface FeedbackToast {
  id: number;
  level: "error" | "success" | "info";
  title: string;
  message: string;
}

export interface AsyncTaskContext {
  setProgress: (percent: number | null, label?: string) => void;
  setLabel: (label: string, subLabel?: string | null) => void;
}

export interface RunAsyncTaskOptions<T> {
  /** Unique task key used for button loading state & duplicate-click prevention */
  key: string;
  /** Human-readable Chinese status text shown while running (e.g. "正在排版与碰撞校验…") */
  label: string;
  /** Delay before showing the global floating progress indicator (default: 900ms ≈ 1s) */
  delayMs?: number;
  /** Initial determinate progress 0..100, or null/undefined for indeterminate animation */
  initialProgress?: number | null;
  /** Allow multiple invocations with the same key simultaneously (default: false) */
  allowConcurrent?: boolean;
  /** Prefix title for error toast when operation fails */
  errorTitle?: string;
  /** Optional success toast message or builder */
  successToast?: string | ((result: T) => string | null);
  /** Suppress automatic error toast if caller handles notifications itself (default: false) */
  silentError?: boolean;
  /** Callback invoked with formatted Chinese error message on failure */
  onError?: (formattedMessage: string) => void;
  /** Whether to rethrow the error to the caller after reporting (default: false) */
  rethrow?: boolean;
}

const DEFAULT_PROGRESS_DELAY_MS = 900;
const ERROR_TOAST_DURATION_MS = 7000;
const SUCCESS_TOAST_DURATION_MS = 3800;

let nextTaskId = 1;
let nextToastId = 1;
let elapsedTicker: ReturnType<typeof setInterval> | null = null;
const toastTimers = new Map<number, ReturnType<typeof setTimeout>>();

export const activeAsyncTasks = ref<ActiveAsyncTask[]>([]);
export const feedbackToasts = ref<FeedbackToast[]>([]);

export const isAnyTaskRunning = computed<boolean>(() => activeAsyncTasks.value.length > 0);

/** Tasks that have exceeded their delay threshold (~1s) and should display the global progress indicator */
export const visibleProgressTasks = computed<ActiveAsyncTask[]>(() =>
  activeAsyncTasks.value.filter((task) => task.elapsedMs >= task.delayMs)
);

export function isTaskRunning(key: string): boolean {
  return activeAsyncTasks.value.some((task) => task.key === key);
}

export function isAnyKeyRunning(keys: string[]): boolean {
  if (!keys.length) return false;
  return activeAsyncTasks.value.some((task) => keys.includes(task.key));
}

function ensureElapsedTicker(): void {
  if (elapsedTicker !== null) return;
  elapsedTicker = setInterval(() => {
    if (activeAsyncTasks.value.length === 0) {
      if (elapsedTicker !== null) {
        clearInterval(elapsedTicker);
        elapsedTicker = null;
      }
      return;
    }
    const now = Date.now();
    for (const task of activeAsyncTasks.value) {
      task.elapsedMs = Math.max(0, now - task.startedAt);
    }
  }, 100);
}

function nextPaint(): Promise<void> {
  return new Promise((resolve) => {
    let settled = false;
    const done = () => {
      if (settled) return;
      settled = true;
      resolve();
    };
    const fallbackTimer = setTimeout(done, 50);
    if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(() => {
        clearTimeout(fallbackTimer);
        done();
      });
    }
  });
}

export function formatErrorMessage(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err ?? "未知错误");
  const cleaned = raw
    .replace(
      /^(PERMISSION_DENIED|IO_ERROR|FILE_NOT_FOUND|INVALID_PARAMS|INTERNAL_ERROR|METHOD_NOT_FOUND):\s*/i,
      ""
    )
    .trim();

  if (!cleaned) {
    return "操作失败，发生未知错误。";
  }

  const lower = cleaned.toLowerCase();
  if (
    lower.includes("permission denied") ||
    lower.includes("errno 13") ||
    lower.includes("os error 13") ||
    lower.includes("operation not permitted") ||
    lower.includes("errno 1")
  ) {
    return `目标目录或文件无写入/访问权限（${cleaned}），请更换有权限的目录后重试。`;
  }
  if (lower.includes("read-only file system") || lower.includes("errno 30") || lower.includes("os error 30")) {
    return `目标位置为只读文件系统（${cleaned}），无法写入文件，请更换保存目录。`;
  }
  if (lower.includes("export directory does not exist")) {
    return cleaned.replace(/Export directory does not exist:\s*/i, "导出目录不存在：");
  }
  if (lower.includes("no such file or directory") || lower.includes("os error 2")) {
    return `找不到指定文件或目录（${cleaned}）。`;
  }
  if (lower.includes("no space left on device") || lower.includes("errno 28")) {
    return `目标磁盘空间不足（${cleaned}），请清理空间后重试。`;
  }
  if (lower.includes("closed stdout unexpectedly") || lower.includes("sidecar")) {
    return `几何计算侧车通信失败：${cleaned}`;
  }
  return cleaned;
}

export function dismissToast(id: number): void {
  const timer = toastTimers.get(id);
  if (timer !== undefined) {
    clearTimeout(timer);
    toastTimers.delete(id);
  }
  feedbackToasts.value = feedbackToasts.value.filter((t) => t.id !== id);
}

export function pushToast(
  level: "error" | "success" | "info",
  title: string,
  message: string,
  durationMs?: number
): number {
  const id = nextToastId++;
  const next: FeedbackToast = { id, level, title, message };
  // Keep at most 4 toasts visible
  feedbackToasts.value = [...feedbackToasts.value.slice(-3), next];

  const ttl =
    durationMs ?? (level === "error" ? ERROR_TOAST_DURATION_MS : SUCCESS_TOAST_DURATION_MS);
  if (ttl > 0) {
    const timer = setTimeout(() => {
      dismissToast(id);
    }, ttl);
    toastTimers.set(id, timer);
  }
  return id;
}

/**
 * Execute an asynchronous operation with unified loading state, duplicate-click guard,
 * delayed (>~1s) progress feedback, and automatic Chinese error reporting.
 */
export async function runAsyncTask<T>(
  options: RunAsyncTaskOptions<T>,
  fn: (ctx: AsyncTaskContext) => Promise<T>
): Promise<T | undefined> {
  if (!options.allowConcurrent && isTaskRunning(options.key)) {
    return undefined;
  }

  const taskId = nextTaskId++;
  const task: ActiveAsyncTask = {
    id: taskId,
    key: options.key,
    label: options.label,
    subLabel: null,
    progress:
      options.initialProgress !== undefined && options.initialProgress !== null
        ? Math.max(0, Math.min(100, Math.round(options.initialProgress)))
        : null,
    startedAt: Date.now(),
    elapsedMs: 0,
    delayMs: options.delayMs ?? DEFAULT_PROGRESS_DELAY_MS,
  };

  activeAsyncTasks.value = [...activeAsyncTasks.value, task];
  ensureElapsedTicker();

  const ctx: AsyncTaskContext = {
    setProgress(percent: number | null, label?: string) {
      const target = activeAsyncTasks.value.find((item) => item.id === taskId);
      if (!target) return;
      target.progress =
        percent === null ? null : Math.max(0, Math.min(100, Math.round(percent)));
      if (label !== undefined) {
        target.label = label;
      }
    },
    setLabel(label: string, subLabel?: string | null) {
      const target = activeAsyncTasks.value.find((item) => item.id === taskId);
      if (!target) return;
      target.label = label;
      if (subLabel !== undefined) {
        target.subLabel = subLabel;
      }
    },
  };

  try {
    // Allow browser to paint the button spinner & disabled state immediately
    await nextPaint();
    const result = await fn(ctx);
    if (options.successToast) {
      const msg =
        typeof options.successToast === "function"
          ? options.successToast(result)
          : options.successToast;
      if (msg) {
        pushToast("success", "操作完成", msg);
      }
    }
    return result;
  } catch (err) {
    const formatted = formatErrorMessage(err);
    options.onError?.(formatted);
    if (!options.silentError) {
      pushToast("error", options.errorTitle || "操作失败", formatted);
    }
    if (options.rethrow) {
      throw new Error(formatted);
    }
    return undefined;
  } finally {
    activeAsyncTasks.value = activeAsyncTasks.value.filter((item) => item.id !== taskId);
    if (activeAsyncTasks.value.length === 0 && elapsedTicker !== null) {
      clearInterval(elapsedTicker);
      elapsedTicker = null;
    }
  }
}

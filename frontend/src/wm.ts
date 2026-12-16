// `data.module` makes Prism focus an existing window instead of opening a duplicate.

import { createWindowManager } from "@prism-wm/vue";

export const DOCK_HEIGHT = 64;

const APPS: Record<string, { defaultWidth: number; defaultHeight: number; minWidth?: number; minHeight?: number }> = {
  inbox: { defaultWidth: 440, defaultHeight: 640, minWidth: 360, minHeight: 360 },
  topic: { defaultWidth: 960, defaultHeight: 640, minWidth: 640, minHeight: 420 },
  task: { defaultWidth: 640, defaultHeight: 620, minWidth: 460, minHeight: 360 },
  "new-topic": { defaultWidth: 520, defaultHeight: 640, minWidth: 420, minHeight: 420 },
  "new-task": { defaultWidth: 620, defaultHeight: 660, minWidth: 480, minHeight: 420 },
  propose: { defaultWidth: 500, defaultHeight: 560, minWidth: 420, minHeight: 380 },
  "close-topic": { defaultWidth: 480, defaultHeight: 380, minWidth: 400, minHeight: 300 },
  agents: { defaultWidth: 640, defaultHeight: 660, minWidth: 460, minHeight: 420 },
  profile: { defaultWidth: 540, defaultHeight: 560, minWidth: 420, minHeight: 380 },
  room: { defaultWidth: 940, defaultHeight: 660, minWidth: 460, minHeight: 400 },
};

export const wm = createWindowManager({
  taskbarHeight: DOCK_HEIGHT,
  resolveApp: (appId) => APPS[appId],
  getMinimizeTarget: (id) => document.querySelector(`[data-dock-window="${id}"]`)?.getBoundingClientRect() ?? null,
});

function centered(width: number, height: number) {
  return {
    x: Math.max(8, Math.round((window.innerWidth - width) / 2)),
    y: Math.max(8, Math.round((window.innerHeight - DOCK_HEIGHT - height) / 2)),
  };
}

export const open = {
  inbox: () => wm.openWindow("inbox", { title: "Inbox", x: 16, y: 16, data: { module: "inbox" } }),
  topic: (topicId: string, title: string) =>
    wm.openWindow("topic", { title, data: { module: `topic:${topicId}`, topicId } }),
  task: (taskId: number, title = `Task #${taskId}`) =>
    wm.openWindow("task", { title, data: { module: `task:${taskId}`, taskId } }),
  newTopic: () => wm.openWindow("new-topic", { title: "New topic", ...centered(520, 640), data: { module: "new-topic" } }),
  newTask: (topicId: string) =>
    wm.openWindow("new-task", { title: `New task · ${topicId}`, ...centered(620, 660), data: { module: `new-task:${topicId}`, topicId } }),
  propose: (topicId: string) =>
    wm.openWindow("propose", { title: `Propose · ${topicId}`, ...centered(500, 560), data: { module: `propose:${topicId}`, topicId } }),
  closeTopic: (topicId: string) =>
    wm.openWindow("close-topic", { title: `Close · ${topicId}`, ...centered(480, 380), data: { module: `close:${topicId}`, topicId } }),
  agents: () => wm.openWindow("agents", { title: "Agents", ...centered(640, 660), data: { module: "agents" } }),
  profile: () => wm.openWindow("profile", { title: "You", ...centered(540, 560), data: { module: "profile" } }),
  room: (topicId: string, title: string) =>
    wm.openWindow("room", { title: `Room · ${title}`, ...centered(940, 660), data: { module: `room:${topicId}`, topicId } }),
};

// Every window of a topic except its tasks' ones, which only know their task (see TaskWindow).
export function closeTopicWindows(topicId: string) {
  for (const w of [...wm.getState().windows]) if (w.data?.topicId === topicId) wm.closeWindow(w.id);
}

export function focusedTopic(): string | null {
  const s = wm.getState();
  const win = s.windows.find((w) => w.id === s.activeWindowId);
  if (!win || win.isMinimized || win.appId !== "topic") return null;
  return (win.data?.topicId as string) ?? null;
}

import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";
import { forgetPanelConversations } from "./components/DocumentAssistant";
import { forgetExtensions } from "./extensions/useExtensions";
import { clearConversation } from "./lib/conversation";
import { forgetDocumentTree } from "./lib/useDocumentTree";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  // The assistant keeps its conversations in memory across visits (lib/conversationStore.ts); tests start empty.
  clearConversation();
  forgetPanelConversations();
  // The documents tree is shared between views and pages; every test asks its own mocked API.
  forgetDocumentTree();
  // GET /api/extensions is read once per page load; every test asks its own mocked API.
  forgetExtensions();
});

// jsdom does not implement scrollIntoView.
Element.prototype.scrollIntoView = function scrollIntoView() {};

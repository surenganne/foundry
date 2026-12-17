"use server";

import { apiCall } from "@/lib/api-client";
import type { CommentWithOwner } from "@/services/comment.service";

const VALID_TARGET_TYPES = ["idea", "proposal", "task", "document"] as const;
type TargetType = (typeof VALID_TARGET_TYPES)[number];

// Default page size for cursor-mode comment loading (matches the comment
// component's infinite-scroll page size).
const DEFAULT_COMMENT_PAGE_SIZE = 10;

/**
 * Get comments for any entity type, with agent owner resolution.
 *
 * Cursor-paginated (newest-first, one page of `opts.limit`). Pass `opts.cursor` (a comment uuid) to load the page
 * strictly older than it. The returned `nextCursor`/`hasMore` drive infinite scroll.
 */
export async function getCommentsAction(
  targetType: TargetType,
  targetUuid: string,
  opts?: { cursor?: string | null; limit?: number }
): Promise<
  | {
      success: true;
      comments: CommentWithOwner[];
      total: number;
      nextCursor: string | null;
      hasMore: boolean;
    }
  | { success: false; error: string }
> {
  if (!VALID_TARGET_TYPES.includes(targetType)) {
    return { success: false, error: `Invalid target type: ${targetType}` };
  }
  const result = await apiCall<{
    comments: CommentWithOwner[];
    total: number;
    nextCursor: string | null;
    hasMore: boolean;
  }>("/comments", {
    query: {
      targetType,
      targetUuid,
      cursor: opts?.cursor ?? undefined,
      limit: opts?.limit ?? DEFAULT_COMMENT_PAGE_SIZE,
    },
  });
  if (!result.ok) {
    return { success: false, error: result.status === 401 ? "Unauthorized" : "Failed to load comments" };
  }
  const { comments, total, nextCursor, hasMore } = result.data;
  return { success: true, comments, total, nextCursor: nextCursor ?? null, hasMore: hasMore ?? false };
}

/**
 * Create a comment on any entity type. The dashboard header makes the backend record the `comment_added` activity.
 */
export async function createCommentAction(
  targetType: TargetType,
  targetUuid: string,
  content: string
): Promise<
  | { success: true; comment: CommentWithOwner }
  | { success: false; error: string }
> {
  if (!VALID_TARGET_TYPES.includes(targetType)) {
    return { success: false, error: `Invalid target type: ${targetType}` };
  }
  if (!content.trim()) {
    return { success: false, error: "Comment content is required" };
  }
  const result = await apiCall<CommentWithOwner>("/comments", {
    method: "POST",
    body: { targetType, targetUuid, content: content.trim() },
  });
  if (result.ok) return { success: true, comment: result.data };
  return { success: false, error: result.status === 401 ? "Unauthorized" : "Failed to create comment" };
}

/**
 * Delete a comment as the signed-in user. Ownership is decided by the backend from the stored author.
 */
export async function deleteCommentAction(
  commentUuid: string
): Promise<{ success: true } | { success: false; error: string }> {
  const result = await apiCall(`/comments/${encodeURIComponent(commentUuid)}`, { method: "DELETE" });
  if (result.ok) return { success: true };
  return { success: false, error: result.status === 401 ? "Unauthorized" : "Failed to delete comment" };
}

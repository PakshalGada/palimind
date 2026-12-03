import type { KnowledgeSpace, Project } from '../types';

/**
 * One resolved target for the Knowledge surface.
 *
 * A space is addressed through the `field` scope (the active space is the
 * active field). A project keeps its own private index in
 * `~/.palimind/projects/<id>` and is addressed with `project:<id>`.
 */
export interface KnowledgeSurfaceScope {
  kind: 'space' | 'project';
  /** Value passed to `/api/document/*` and chat as `scope`. */
  scope: string;
  /** Space registry id, or null for a project. */
  spaceId: string | null;
  name: string;
  /** Folder the user sees (space root or project workspace). */
  root: string;
  isProject: boolean;
}

export function knowledgeScopeForSpace(space: KnowledgeSpace | null): KnowledgeSurfaceScope | null {
  if (!space) return null;
  return {
    kind: 'space',
    scope: 'field',
    spaceId: space.id,
    name: space.name,
    root: space.root,
    isProject: false,
  };
}

export function knowledgeScopeForProject(project: Project | null): KnowledgeSurfaceScope | null {
  if (!project) return null;
  return {
    kind: 'project',
    scope: `project:${project.id}`,
    spaceId: null,
    name: project.name,
    root: project.workspace_path || '',
    isProject: true,
  };
}

/** Storage key for the last tab the user had open in a given scope. */
export function knowledgeTabKeyFor(scope: string | null | undefined): string {
  return `palimind:knowledge:tab:${scope || 'field'}`;
}

export function knowledgeTabKey(scope: KnowledgeSurfaceScope | null): string {
  return knowledgeTabKeyFor(scope?.scope);
}

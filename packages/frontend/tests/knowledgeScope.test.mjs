import test from 'node:test';
import assert from 'node:assert/strict';
import {
  knowledgeScopeForProject,
  knowledgeScopeForSpace,
  knowledgeTabKey,
} from '../src/lib/knowledgeScope.ts';

const space = {
  id: 's1',
  name: 'Research',
  slug: 'research',
  root: '/tmp/research',
  kind: 'linked',
  source_dir: 'sources',
  icon: 'book',
};

test('a space keeps the field scope and its registry id', () => {
  const scope = knowledgeScopeForSpace(space);
  assert.equal(scope?.kind, 'space');
  assert.equal(scope?.scope, 'field');
  assert.equal(scope?.spaceId, 's1');
  assert.equal(scope?.root, '/tmp/research');
  assert.equal(scope?.isProject, false);
});

test('a project uses the project scope and the workspace folder', () => {
  const scope = knowledgeScopeForProject({
    id: 'p1',
    name: 'Client',
    description: '',
    workspace_path: '/tmp/client',
    created_at: 0,
    updated_at: 0,
    last_opened_at: null,
    scope: 'project:p1',
    kb: {},
  });
  assert.equal(scope?.kind, 'project');
  assert.equal(scope?.scope, 'project:p1');
  assert.equal(scope?.spaceId, null);
  assert.equal(scope?.root, '/tmp/client');
  assert.equal(scope?.isProject, true);
});

test('missing scope targets resolve to null', () => {
  assert.equal(knowledgeScopeForSpace(null), null);
  assert.equal(knowledgeScopeForProject(null), null);
});

test('tab storage is namespaced by scope', () => {
  assert.notEqual(
    knowledgeTabKey(knowledgeScopeForSpace(space)),
    knowledgeTabKey(knowledgeScopeForProject({ id: 'p1' })),
  );
});

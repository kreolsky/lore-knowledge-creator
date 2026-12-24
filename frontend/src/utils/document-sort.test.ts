import { describe, it, expect } from 'vitest';
import { sortDocumentsForChat, sortReferences } from './document-sort';
import { buildParentMap } from './document-hierarchy';
import type { Document, Reference } from '../types';

function makeDoc(overrides: Partial<Document> & { document_id: string; title: string }): Document {
  return {
    project_id: 'proj1',
    parent_id: null,
    content: '',
    path: '',
    is_index: false,
    updated_at: '2025-01-01T00:00:00Z',
    created_at: '2025-01-01T00:00:00Z',
    ...overrides,
  };
}

function makeRef(overrides: Partial<Reference> & { reference_id: string; title: string }): Reference {
  return {
    project_id: 'proj1',
    document_id: null,
    media_type: 'markdown',
    source_url: null,
    content: '',
    processing_status: null,
    file_path: null,
    file_meta: null,
    updated_at: '2025-01-01T00:00:00Z',
    created_at: '2025-01-01T00:00:00Z',
    ...overrides,
  };
}

describe('buildParentMap', () => {
  it('builds correct map from flat document list', () => {
    const docs = [
      makeDoc({ document_id: 'a', title: 'A', parent_id: 'b' }),
      makeDoc({ document_id: 'b', title: 'B', parent_id: null }),
    ];
    const map = buildParentMap(docs);
    expect(map.get('a')).toBe('b');
    expect(map.get('b')).toBe(null);
  });

  it('handles null parent_id (root docs)', () => {
    const docs = [makeDoc({ document_id: 'root', title: 'Root', parent_id: null })];
    const map = buildParentMap(docs);
    expect(map.get('root')).toBe(null);
  });
});

describe('sortReferences', () => {
  it('name match tier ordering', () => {
    const refs = [
      makeRef({ reference_id: '1', title: 'Alpha Beta' }),
      makeRef({ reference_id: '2', title: 'Alpha' }),
    ];
    const result = sortReferences(refs, 'alpha');
    expect(result[0].reference_id).toBe('2');
    expect(result[1].reference_id).toBe('1');
  });

  it('recency fallback when same tier', () => {
    const refs = [
      makeRef({ reference_id: 'a', title: 'Alpha', updated_at: '2025-01-01T00:00:00Z' }),
      makeRef({ reference_id: 'b', title: 'Alpha Beta', updated_at: '2025-06-01T00:00:00Z' }),
    ];
    const result = sortReferences(refs, 'alpha');
    expect(result[0].reference_id).toBe('a');
    expect(result[1].reference_id).toBe('b');
  });

  it('empty input array', () => {
    const result = sortReferences([], 'query');
    expect(result).toEqual([]);
  });
});

describe('sortDocumentsForChat', () => {
  it('anchor document comes first', () => {
    const docs = [
      makeDoc({ document_id: 'other', title: 'Other' }),
      makeDoc({ document_id: 'anchor', title: 'Anchor' }),
    ];
    const map = buildParentMap(docs);
    const result = sortDocumentsForChat(docs, 'anchor', map);
    expect(result[0].document_id).toBe('anchor');
  });

  it('orders by tree distance ascending from anchor', () => {
    const docs = [
      makeDoc({ document_id: 'root', title: 'Root', parent_id: null }),
      makeDoc({ document_id: 'anchor', title: 'Anchor', parent_id: 'root' }),
      makeDoc({ document_id: 'sibling', title: 'Sibling', parent_id: 'root' }),
      makeDoc({ document_id: 'cousin', title: 'Cousin', parent_id: 'sibling' }),
    ];
    const map = buildParentMap(docs);
    const result = sortDocumentsForChat(docs, 'anchor', map);
    expect(result.map(d => d.document_id)).toEqual(['anchor', 'root', 'sibling', 'cousin']);
  });

  it('descendants beat non-descendants at same tree distance', () => {
    // anchor's child (distance 1) vs anchor's parent (distance 1) — child wins
    const docs = [
      makeDoc({ document_id: 'parent', title: 'Parent', parent_id: null }),
      makeDoc({ document_id: 'anchor', title: 'Anchor', parent_id: 'parent' }),
      makeDoc({ document_id: 'child', title: 'Child', parent_id: 'anchor' }),
    ];
    const map = buildParentMap(docs);
    const result = sortDocumentsForChat(docs, 'anchor', map);
    expect(result.map(d => d.document_id)).toEqual(['anchor', 'child', 'parent']);
  });

  it('falls back to sort_key ASC at same distance and kinship (tree order)', () => {
    // updated_at is intentionally inverse to sort_key to prove sort_key wins.
    const docs = [
      makeDoc({ document_id: 'root', title: 'Root', parent_id: null, sort_key: 'a0' }),
      makeDoc({ document_id: 'anchor', title: 'Anchor', parent_id: 'root', sort_key: 'a1' }),
      makeDoc({ document_id: 'first', title: 'B First', parent_id: 'root', sort_key: 'a2', updated_at: '2025-01-01T00:00:00Z' }),
      makeDoc({ document_id: 'second', title: 'A Second', parent_id: 'root', sort_key: 'a5', updated_at: '2025-06-01T00:00:00Z' }),
    ];
    const map = buildParentMap(docs);
    const result = sortDocumentsForChat(docs, 'anchor', map);
    expect(result[0].document_id).toBe('anchor');
    expect(result[1].document_id).toBe('root');
    expect(result[2].document_id).toBe('first');
    expect(result[3].document_id).toBe('second');
  });

  it('falls back to document_id at same sort_key', () => {
    const docs = [
      makeDoc({ document_id: 'root', title: 'Root', parent_id: null, sort_key: 'a0' }),
      makeDoc({ document_id: 'anchor', title: 'Anchor', parent_id: 'root', sort_key: 'a1' }),
      makeDoc({ document_id: 'b', title: 'Beta', parent_id: 'root', sort_key: 'a5' }),
      makeDoc({ document_id: 'a', title: 'alpha', parent_id: 'root', sort_key: 'a5' }),
    ];
    const map = buildParentMap(docs);
    const result = sortDocumentsForChat(docs, 'anchor', map);
    expect(result.map(d => d.document_id)).toEqual(['anchor', 'root', 'a', 'b']);
  });

  it('null anchor: sort by sort_key ASC', () => {
    const docs = [
      makeDoc({ document_id: 'a', title: 'Alpha', sort_key: 'a5', updated_at: '2025-01-01T00:00:00Z' }),
      makeDoc({ document_id: 'b', title: 'Beta', sort_key: 'a1', updated_at: '2025-06-01T00:00:00Z' }),
    ];
    const map = buildParentMap(docs);
    const result = sortDocumentsForChat(docs, null, map);
    expect(result.map(d => d.document_id)).toEqual(['b', 'a']);
  });

  it('disconnected subtree: still sorts the docs, anchor first', () => {
    const docs = [
      makeDoc({ document_id: 'anchor', title: 'Anchor', parent_id: null }),
      makeDoc({ document_id: 'foreign', title: 'Foreign', parent_id: 'unknown' }),
    ];
    const map = buildParentMap(docs);
    const result = sortDocumentsForChat(docs, 'anchor', map);
    expect(result[0].document_id).toBe('anchor');
    expect(result[1].document_id).toBe('foreign');
  });

  it('foreign-tree depth ordering via virtual project root', () => {
    // Tree:
    // A
    //   B (anchor)
    //   C
    // D
    //   E
    //     F
    const docs = [
      makeDoc({ document_id: 'A', title: 'A', parent_id: null }),
      makeDoc({ document_id: 'B', title: 'B', parent_id: 'A' }),
      makeDoc({ document_id: 'C', title: 'C', parent_id: 'A' }),
      makeDoc({ document_id: 'D', title: 'D', parent_id: null }),
      makeDoc({ document_id: 'E', title: 'E', parent_id: 'D' }),
      makeDoc({ document_id: 'F', title: 'F', parent_id: 'E' }),
    ];
    const map = buildParentMap(docs);
    const result = sortDocumentsForChat(docs, 'B', map);
    expect(result.map(d => d.document_id)).toEqual(['B', 'A', 'C', 'D', 'E', 'F']);
  });

  it('name-match tiebreaker at same tree distance and kinship', () => {
    const docs = [
      makeDoc({ document_id: 'root', title: 'Root', parent_id: null }),
      makeDoc({ document_id: 'anchor', title: 'Anchor', parent_id: 'root' }),
      makeDoc({ document_id: 'exact', title: 'Alpha', parent_id: 'root', updated_at: '2025-01-01T00:00:00Z' }),
      makeDoc({ document_id: 'prefix', title: 'Alpha Beta', parent_id: 'root', updated_at: '2025-06-01T00:00:00Z' }),
      makeDoc({ document_id: 'contains', title: 'X-Alpha-Y', parent_id: 'root', updated_at: '2025-09-01T00:00:00Z' }),
    ];
    const map = buildParentMap(docs);
    const result = sortDocumentsForChat(docs, 'anchor', map, 'alpha');
    expect(result[0].document_id).toBe('anchor');
    expect(result[1].document_id).toBe('root');
    expect(result[2].document_id).toBe('exact');
    expect(result[3].document_id).toBe('prefix');
    expect(result[4].document_id).toBe('contains');
  });

  it('null anchor with query: name-match ordering', () => {
    const docs = [
      makeDoc({ document_id: 'exact', title: 'Alpha', updated_at: '2025-01-01T00:00:00Z' }),
      makeDoc({ document_id: 'prefix', title: 'Alpha Beta', updated_at: '2025-06-01T00:00:00Z' }),
      makeDoc({ document_id: 'contains', title: 'X-Alpha-Y', updated_at: '2025-09-01T00:00:00Z' }),
    ];
    const map = buildParentMap(docs);
    const result = sortDocumentsForChat(docs, null, map, 'alpha');
    expect(result[0].document_id).toBe('exact');
    expect(result[1].document_id).toBe('prefix');
    expect(result[2].document_id).toBe('contains');
  });

  it('null anchor without query: sort_key ASC (tree order)', () => {
    const docs = [
      makeDoc({ document_id: 'a', title: 'Alpha', sort_key: 'a5', updated_at: '2025-06-01T00:00:00Z' }),
      makeDoc({ document_id: 'b', title: 'Beta', sort_key: 'a1', updated_at: '2025-01-01T00:00:00Z' }),
    ];
    const map = buildParentMap(docs);
    const result = sortDocumentsForChat(docs, null, map, '');
    expect(result.map(d => d.document_id)).toEqual(['b', 'a']);
  });
});

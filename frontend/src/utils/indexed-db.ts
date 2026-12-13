/** IndexedDB feature probe shared by the local caches. */

/** False in private modes and test environments that ship no IndexedDB. */
export function hasIndexedDb(): boolean {
  return typeof indexedDB !== 'undefined' && indexedDB !== null;
}

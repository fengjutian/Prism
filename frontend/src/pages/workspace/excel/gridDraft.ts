import type {IWorkbookData} from "@univerjs/presets";
export function draftStore(key: string, value?: IWorkbookData | null) {
  return new Promise<IWorkbookData | undefined>((resolve, reject) => {
    const opening = indexedDB.open("prism-excel", 1);
    opening.onupgradeneeded = () => opening.result.createObjectStore("drafts");
    opening.onerror = () => reject(opening.error);
    opening.onsuccess = () => {
      const db = opening.result;
      const transaction = db.transaction("drafts", value === undefined ? "readonly" : "readwrite");
      const store = transaction.objectStore("drafts");
      transaction.onabort = () => reject(transaction.error);
      try {
        const request =
          value === undefined ? store.get(key) : value === null ? store.delete(key) : store.put(value, key);
        transaction.oncomplete = () => resolve(value === undefined ? request.result : undefined);
      } catch (error) {
        reject(error);
      } finally {
        db.close();
      }
    };
  });
}

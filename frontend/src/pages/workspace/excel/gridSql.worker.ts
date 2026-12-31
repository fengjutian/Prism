import initSqlJs from "sql.js";
import binary from "sql.js/dist/sql-wasm.wasm?url";
import type {Matrix} from "./gridAnalysis";

self.onmessage = async ({data}: {data: {bytes: ArrayBuffer; sql: string}}) => {
  try {
    if (!/^\s*select\s/i.test(data.sql) || data.sql.length > 5000) throw Error();
    const SQL = await initSqlJs({locateFile: () => binary});
    const db = new SQL.Database(new Uint8Array(data.bytes));
    try {
      db.run("PRAGMA trusted_schema=OFF");
      db.run("PRAGMA query_only=ON");
      const statement = db.prepare(data.sql);
      try {
        const result: Matrix = [statement.getColumnNames()];
        let characters = 0;
        while (statement.step()) {
          if ((result.length + 1) * result[0].length > 50000) throw Error();
          result.push(
            statement.get().map((v) => {
              if (v instanceof Uint8Array) throw Error();
              characters += String(v).length;
              if (characters > 4000000) throw Error();
              return v;
            }),
          );
        }
        self.postMessage(result);
      } finally {
        statement.free();
      }
    } finally {
      db.close();
    }
  } catch {
    self.postMessage(null);
  }
};

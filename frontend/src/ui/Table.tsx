import type { ReactNode } from "react";
import "./Table.css";

export interface Column<Row> {
  readonly header: string;
  readonly cell: (row: Row) => ReactNode;
  /** Numbers line up on the right. */
  readonly numeric?: boolean;
}

interface Props<Row> {
  /** Says what the table lists. Visible only to screen readers, so put a heading above the table. */
  readonly caption: string;
  /** The first column names the row. */
  readonly columns: readonly Column<Row>[];
  readonly rows: readonly Row[];
  readonly rowKey: (row: Row) => string;
}

/** On a phone each row becomes a list of "header: value". For no rows, show Empty instead of a table. */
export function Table<Row>({ caption, columns, rows, rowKey }: Props<Row>) {
  // The phone layout changes `display`, which removes table semantics in browsers. The roles keep them.
  return (
    <table className="table" role="table">
      <caption className="visually-hidden">{caption}</caption>
      <thead role="rowgroup">
        <tr role="row">
          {columns.map((column) => (
            <th
              key={column.header}
              role="columnheader"
              scope="col"
              className={column.numeric ? "table-numeric" : undefined}
            >
              {column.header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody role="rowgroup">
        {rows.map((row) => (
          <tr key={rowKey(row)} role="row">
            {columns.map((column, index) => {
              const className = column.numeric ? "table-numeric" : undefined;
              return index === 0 ? (
                <th key={column.header} role="rowheader" scope="row">
                  {column.cell(row)}
                </th>
              ) : (
                <td key={column.header} role="cell" className={className} data-header={column.header}>
                  <div>{column.cell(row)}</div>
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/* SQL Syntax Highlighter for editable overlay code editor and history cards. */
(function (global) {
  "use strict";

  const KEYWORDS = new Set([
    "SELECT", "FROM", "WHERE", "JOIN", "INNER", "LEFT", "RIGHT", "FULL", "OUTER",
    "CROSS", "ON", "USING", "AND", "OR", "NOT", "IN", "IS", "NULL", "LIKE", "ILIKE",
    "BETWEEN", "GROUP", "BY", "HAVING", "ORDER", "ASC", "DESC", "LIMIT", "OFFSET",
    "AS", "DISTINCT", "UNION", "ALL", "CASE", "WHEN", "THEN", "ELSE", "END", "WITH",
    "EXISTS", "CAST", "TRUE", "FALSE", "CREATE", "TABLE", "PRIMARY", "KEY", "FOREIGN",
    "REFERENCES", "DEFAULT", "INTERSECT", "EXCEPT", "EXTRACT", "INTERVAL"
  ]);

  const FUNCTIONS = new Set([
    "COUNT", "SUM", "AVG", "MIN", "MAX", "ROUND", "COALESCE", "IFNULL", "NULLIF",
    "CONCAT", "UPPER", "LOWER", "LENGTH", "CHAR_LENGTH", "DATE_FORMAT", "TO_CHAR",
    "STRFTIME", "YEAR", "MONTH", "DAY", "NOW", "CURRENT_DATE", "CURRENT_TIMESTAMP",
    "SUBSTR", "SUBSTRING", "TRIM", "ABS", "FLOOR", "CEIL", "RANK", "DENSE_RANK",
    "ROW_NUMBER", "OVER", "PARTITION"
  ]);

  function escapeHtml(text) {
    return String(text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  /**
   * Tokenize SQL into syntax-highlighted HTML spans without corrupting strings/comments.
   */
  function highlightSQL(source) {
    if (!source) return "";
    const src = String(source);
    let out = "";
    let i = 0;
    const n = src.length;

    while (i < n) {
      const ch = src[i];

      // Single-line comment --
      if (ch === "-" && src[i + 1] === "-") {
        let j = i + 2;
        while (j < n && src[j] !== "\n") j++;
        out += `<span class="tok-comment">${escapeHtml(src.slice(i, j))}</span>`;
        i = j;
        continue;
      }

      // Block comment /* ... */
      if (ch === "/" && src[i + 1] === "*") {
        let j = i + 2;
        while (j < n && !(src[j] === "*" && src[j + 1] === "/")) j++;
        j = Math.min(n, j + 2);
        out += `<span class="tok-comment">${escapeHtml(src.slice(i, j))}</span>`;
        i = j;
        continue;
      }

      // Single-quoted string literal
      if (ch === "'") {
        let j = i + 1;
        while (j < n) {
          if (src[j] === "'" && src[j + 1] === "'") {
            j += 2;
            continue;
          }
          if (src[j] === "\\" && j + 1 < n) {
            j += 2;
            continue;
          }
          if (src[j] === "'") {
            j++;
            break;
          }
          j++;
        }
        out += `<span class="tok-string">${escapeHtml(src.slice(i, j))}</span>`;
        i = j;
        continue;
      }

      // Backtick or double-quoted identifier
      if (ch === "`" || ch === '"') {
        let j = i + 1;
        while (j < n && src[j] !== ch) j++;
        j = Math.min(n, j + 1);
        out += `<span class="tok-ident">${escapeHtml(src.slice(i, j))}</span>`;
        i = j;
        continue;
      }

      // Numbers
      if (/[0-9]/.test(ch) && (i === 0 || !/[A-Za-z_]/.test(src[i - 1]))) {
        let j = i + 1;
        while (j < n && /[0-9.]/.test(src[j])) j++;
        out += `<span class="tok-number">${escapeHtml(src.slice(i, j))}</span>`;
        i = j;
        continue;
      }

      // Words (keywords / functions / identifiers)
      if (/[A-Za-z_]/.test(ch)) {
        let j = i + 1;
        while (j < n && /[A-Za-z0-9_]/.test(src[j])) j++;
        const word = src.slice(i, j);
        const upper = word.toUpperCase();
        // Check if followed by '(' ignoring whitespace
        let k = j;
        while (k < n && src[k] === " ") k++;
        if (FUNCTIONS.has(upper) && src[k] === "(") {
          out += `<span class="tok-func">${escapeHtml(word)}</span>`;
        } else if (KEYWORDS.has(upper)) {
          out += `<span class="tok-kw">${escapeHtml(word)}</span>`;
        } else {
          out += escapeHtml(word);
        }
        i = j;
        continue;
      }

      // Operators & punctuation
      if (/[=<>!+\-*/(),;.]/.test(ch)) {
        out += `<span class="tok-op">${escapeHtml(ch)}</span>`;
        i++;
        continue;
      }

      out += escapeHtml(ch);
      i++;
    }

    // Preserve trailing newline height in overlay editor
    if (src.endsWith("\n")) {
      out += " ";
    }
    return out;
  }

  global.SQLHighlighter = { highlightSQL, escapeHtml };
})(window);

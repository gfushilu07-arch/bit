-- Pandoc filter for the documentation site (build.py).
--
-- The files carry a <details> table of contents for GitHub, which the
-- site's sidebar replaces. The gfm reader hands it over as raw HTML blocks
-- around a bullet list; drop everything from <details> to </details> when
-- the summary is the table of contents.
function Pandoc(doc)
  local out = {}
  local blocks = doc.blocks
  local i = 1
  while i <= #blocks do
    local b = blocks[i]
    local is_toc = false
    if b.t == "RawBlock" and b.text:match("<details>") then
      if b.text:match("Table of contents") then
        is_toc = true
      else
        local n = blocks[i + 1]
        is_toc = n ~= nil and n.t == "RawBlock" and n.text:match("Table of contents") ~= nil
      end
    end
    if is_toc then
      while i <= #blocks and not (blocks[i].t == "RawBlock" and blocks[i].text:match("</details>")) do
        i = i + 1
      end
      i = i + 1
    else
      table.insert(out, b)
      i = i + 1
    end
  end
  doc.blocks = out
  return doc
end

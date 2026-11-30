function strip(s,   out, a, b, p) {
  out = ""
  while (length(s) > 0) {
    if (in_c) {
      p = index(s, "*/")
      if (p == 0) return ""
      in_c = 0
      s = substr(s, p + 2)
    } else {
      a = index(s, "/*"); b = index(s, "//")
      if (a == 0 && b == 0) return out s
      if (b > 0 && (a == 0 || b < a)) return out substr(s, 1, b - 1)
      out = out substr(s, 1, a - 1)
      in_c = 1
      s = substr(s, a + 2)
    }
  }
  return out
}
{ code = strip($0); if (code ~ /[^ \t\r]/) n++ }
END { print n + 0 }

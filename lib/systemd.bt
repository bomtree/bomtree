# Systemd unit and /usr/share/factory/etc configuration helpers.

def systemd_service(name, description, exec_start, after = None, wanted_by = "multi-user.target", user = None, restart = "on-failure"):
    """Returns canonical systemd unit file contents for /usr/lib/systemd/system/<name>.service."""
    lines = ["[Unit]", "Description=" + description]
    if after:
        lines.append("After=" + " ".join(after))
    lines.extend(["", "[Service]", "ExecStart=" + exec_start])
    if user:
        lines.append("User=" + user)
    if restart:
        lines.append("Restart=" + restart)
    lines.extend(["", "[Install]", "WantedBy=" + wanted_by, ""])
    return "\n".join(lines)

def factory_config(rel_path, content, mode = "0644"):
    """Generates a shell snippet installing a default config file under $OUT/out/usr/share/factory/etc/."""
    clean = rel_path.lstrip("/")
    return "\n".join([
        'mkdir -p "$(dirname "$OUT/out/usr/share/factory/etc/' + clean + '")"',
        "cat > \"$OUT/out/usr/share/factory/etc/" + clean + "\" <<'BOMTREE_EOF'",
        content.rstrip("\n"),
        "BOMTREE_EOF",
        'chmod ' + mode + ' "$OUT/out/usr/share/factory/etc/' + clean + '"',
    ])

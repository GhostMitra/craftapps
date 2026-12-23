#!/usr/bin/env python3
"""
Build Upstream CraftApp from Main Branch (WebAssembly/Web target)
Clones or uses a local checkout of storytold/{app}, compiles the web target using
upstream packaging scripts (packaging/web/package.sh), extracts the built assets into dist/{app},
and patches index.html with custom domain routing (debarghaya.in).
Bakes git commit provenance directly into Cargo.toml and WebAssembly binaries.
"""

import os
import sys
import argparse
import subprocess
import shutil
import zipfile
import tempfile
import re
import stat
import datetime
from pathlib import Path

APPS = [
    'anicraft',
    'cadcraft',
    'craft-anything',
    'deckcraft',
    'designcraft',
    'effectcraft',
    'fieldcraft',
    'figcraft',
    'filmcraft',
    'gridcraft',
    'lightcraft',
    'loopcraft',
    'mailcraft',
    'materialcraft',
    'notecraft',
    'pcbcraft',
    'pdfcraft',
    'photocraft',
    'solidcraft',
    'soundcraft',
    'stencilcraft',
    'texturecraft',
    'vectorcraft',
    'wordcraft'
]

APP_REPOS = {
    'solidcraft': 'tangency-labs/solidcraft',
    'fieldcraft': 'tangency-labs/fieldcraft',
    'pcbcraft': 'tangency-labs/pcbcraft',
    'mailcraft': 'UCSLabs/mailcraft',
    'notecraft': 'AlienTechSoftware/notecraft',
}

# Upstream font reference commits mapped from official release workflows
APP_FONTS = {
    'anicraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', False),
    'cadcraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', False),
    'craft-anything': ('', False),
    'deckcraft': ('37827adc41fd165f9a9234ac40f94dbad353aa69', False),
    'designcraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', True),
    'effectcraft': ('', False),
    'fieldcraft': ('', False),
    'figcraft': ('37827adc41fd165f9a9234ac40f94dbad353aa69', True),
    'filmcraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', False),
    'gridcraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', False),
    'lightcraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', True),
    'loopcraft': ('', False),
    'mailcraft': ('', False),
    'materialcraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', False),
    'notecraft': ('', False),
    'pcbcraft': ('', False),
    'pdfcraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', False),
    'photocraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', False),
    'solidcraft': ('', False),
    'soundcraft': ('', False),
    'stencilcraft': ('', False),
    'texturecraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', False),
    'vectorcraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', True),
    'wordcraft': ('b076417b5880bd4154bd22f00695b1d28c6bea83', True),
}

ROOT_DIR = Path(__file__).resolve().parent.parent

def patch_index_html(target_dir, app_name):
    """
    Patch index.html with subdomain redirection guard and canonical links.
    """
    index_path = target_dir / "index.html"
    if not index_path.exists():
        print(f"Warning: {index_path} not found for patching")
        return

    content = index_path.read_text(encoding="utf-8")

    # Strip subresource integrity attributes from 1st-party scripts and links to avoid browser caching mismatch
    content = re.sub(r'\s+integrity="sha384-[^"]*"' , '', content)

    redirect_script = f"""
    <!-- CraftApps Domain Router & Redirection Guard -->
    <script>
      (function() {{
        var host = window.location.hostname;
        var path = window.location.pathname;
        if (host === "{app_name}.debarghaya.in" && path.indexOf("/{app_name}") === 0) {{
          var newPath = path.substring("/{app_name}".length) || "/";
          window.location.replace("https://{app_name}.debarghaya.in" + newPath + window.location.search + window.location.hash);
        }}
      }})();
    </script>
    """

    canonical_tag = f'<link rel="canonical" href="https://{app_name}.debarghaya.in/" />'

    if "CraftApps Domain Router" not in content:
        if "<head>" in content:
            content = content.replace("<head>", f"<head>\n{redirect_script}\n    {canonical_tag}")
        elif "<HEAD>" in content:
            content = content.replace("<HEAD>", f"<HEAD>\n{redirect_script}\n    {canonical_tag}")
        else:
            content = f"{redirect_script}\n{canonical_tag}\n" + content
        print(f"[{app_name}] Patched index.html with domain routing guard")
    index_path.write_text(content, encoding="utf-8")

def find_extracted_root(temp_dir):
    """Find directory containing index.html after extraction."""
    if (temp_dir / "index.html").exists():
        return temp_dir
    for p in temp_dir.rglob("index.html"):
        return p.parent
    return temp_dir

def clean_dir(target_dir):
    """Empty target directory while preserving the folder itself."""
    def on_error(func, path, exc_info):
        os.chmod(path, stat.S_IWRITE)
        func(path)

    if target_dir.exists():
        for item in target_dir.iterdir():
            if item.is_dir():
                shutil.rmtree(item, onerror=on_error)
            else:
                try:
                    item.unlink()
                except Exception:
                    pass
    else:
        target_dir.mkdir(parents=True, exist_ok=True)

def clone_repo(repo_url, target_path, branch="main", depth=1):
    print(f"Cloning {repo_url} (branch: {branch})...")
    cmd = ["git", "clone", "--branch", branch]
    if depth:
        cmd.extend(["--depth", str(depth)])
    cmd.extend([repo_url, str(target_path)])
    res = subprocess.run(cmd)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to clone {repo_url}")

def inject_commit_version(repo_path, commit_sha, app_name):
    """
    Bake commit SHA into Cargo.toml version metadata so that env!("CARGO_PKG_VERSION")
    in Rust WebAssembly binaries automatically displays the commit version in the About dialog.
    """
    sha = commit_sha
    if not sha:
        try:
            res = subprocess.run(["git", "-C", str(repo_path), "rev-parse", "HEAD"], capture_output=True, text=True)
            if res.returncode == 0:
                sha = res.stdout.strip()
        except Exception:
            pass

    if not sha or app_name == "mailcraft":
        return sha or "", ""

    short_sha = sha[:7]
    cargo_toml = repo_path / "Cargo.toml"
    new_ver = ""
    if cargo_toml.exists():
        content = cargo_toml.read_text(encoding="utf-8")
        pattern = r'(\[(?:workspace\.)?package\][\s\S]*?version\s*=\s*")([^"\+]+)(")'
        match = re.search(pattern, content)
        if match:
            base_ver = match.group(2).strip()
            new_ver = f"{base_ver}+git.{short_sha}"
            content = re.sub(pattern, rf'\g<1>{new_ver}\g<3>', content, count=1)
            cargo_toml.write_text(content, encoding="utf-8")
            print(f"[{app_name}] Injected commit version into Cargo.toml: {new_ver} (for wasm About dialog)")

    return sha, new_ver

def detect_upstream_fonts_config(repo_path, app_name):
    """
    Detect fonts_ref and web_fonts flag from the cloned upstream repository's release workflow.
    """
    release_yml = repo_path / ".github" / "workflows" / "release.yml"
    if release_yml.exists():
        try:
            content = release_yml.read_text(encoding="utf-8")
            fonts_match = re.search(r'craft-fonts-ref:\s*([a-f0-9]+)', content)
            web_match = re.search(r'web-craft-fonts:\s*(true|false)', content, re.IGNORECASE)
            fref = fonts_match.group(1) if fonts_match else ''
            wfonts = (web_match.group(1).lower() == 'true') if web_match else False
            return fref, wfonts
        except Exception:
            pass
    return None, None

def patch_upstream_sources(repo_path, app_name):
    """
    Patch known upstream bugs for wasm32 compilation before building.
    """
    # 1. PhotoCraft: Fix std::time::Instant and std::time::SystemTime panics on wasm32
    if app_name == "photocraft":
        frame_rs = repo_path / "crates" / "ui-egui" / "src" / "app" / "frame.rs"
        patched_frame = False
        if frame_rs.exists():
            content = frame_rs.read_text(encoding="utf-8")
            target = "prefs_ui::tick(self, ctx, std::time::Instant::now());"
            replacement = (
                "#[cfg(not(target_arch = \"wasm32\"))]\n"
                "        prefs_ui::tick(self, ctx, std::time::Instant::now());\n"
                "        #[cfg(target_arch = \"wasm32\")]\n"
                "        prefs_ui::tick(self, ctx);"
            )
            if target in content:
                content = content.replace(target, replacement)
                frame_rs.write_text(content, encoding="utf-8")
                patched_frame = True
                print("[photocraft] Patched frame.rs to omit Instant::now() on wasm32")

        save_rs = repo_path / "crates" / "ui-egui" / "src" / "prefs" / "prefs_ui" / "save.rs"
        if patched_frame and save_rs.exists():
            content = save_rs.read_text(encoding="utf-8")
            old_fn = "pub fn tick(app: &mut PhotocraftApp, ctx: &egui::Context, now: Instant) {"
            if old_fn in content and '#[cfg(target_arch = "wasm32")]\npub fn tick' not in content:
                wasm_tick = (
                    "#[cfg(not(target_arch = \"wasm32\"))]\n"
                    "pub fn tick(app: &mut PhotocraftApp, ctx: &egui::Context, now: Instant) {\n"
                )
                wasm_tick_body = (
                    "\n#[cfg(target_arch = \"wasm32\")]\n"
                    "pub fn tick(app: &mut PhotocraftApp, ctx: &egui::Context) {\n"
                    "    if !app.prefs_rt.loaded {\n"
                    "        load(app);\n"
                    "    }\n"
                    "    recovery(app);\n"
                    "    sync_rulers(app);\n"
                    "    sync_display_scale(app, ctx);\n"
                    "    sync_appearance(app, ctx);\n"
                    "    crate::theme::set_ui_font_size(ctx, app.session.prefs().interface.ui_font_size);\n"
                    "    presets_store(app);\n"
                    "    sync_tooltips(app, ctx);\n"
                    "    app.sync_recent();\n"
                    "    let style = canvas_style(app);\n"
                    "    if let Some(gpu) = app.gpu.as_ref()\n"
                    "        && app.prefs_rt.gpu_style != Some(style)\n"
                    "    {\n"
                    "        gpu.set_style(style);\n"
                    "        app.prefs_rt.gpu_style = Some(style);\n"
                    "    }\n"
                    "    let rev = app.session.prefs.rev();\n"
                    "    if rev != app.prefs_rt.saved_rev {\n"
                    "        match write_browser_preferences(app) {\n"
                    "            Ok(()) => {\n"
                    "                app.prefs_rt.saved_rev = rev;\n"
                    "                saved(app);\n"
                    "            }\n"
                    "            Err(e) => save_failed(app, &e),\n"
                    "        }\n"
                    "    }\n"
                    "    history_log(app);\n"
                    "}\n"
                )
                content = content.replace(old_fn, wasm_tick)
                anchor = "    history_log(app);\n}"
                if anchor in content:
                    content = content.replace(anchor, anchor + "\n" + wasm_tick_body, 1)
                    save_rs.write_text(content, encoding="utf-8")
                    print("[photocraft] Patched save.rs with wasm32 prefs_ui::tick")

        gpu_rs = repo_path / "crates" / "ui-egui" / "src" / "app" / "gpu.rs"
        if gpu_rs.exists():
            content = gpu_rs.read_text(encoding="utf-8")
            old_gpu = "let now: chrono::DateTime<chrono::Utc> = std::time::SystemTime::now().into();"
            new_gpu = (
                "#[cfg(not(target_arch = \"wasm32\"))]\n"
                "                let now: chrono::DateTime<chrono::Utc> = std::time::SystemTime::now().into();\n"
                "                #[cfg(target_arch = \"wasm32\")]\n"
                "                let now: chrono::DateTime<chrono::Utc> = {\n"
                "                    let d = web_time::SystemTime::now().duration_since(web_time::SystemTime::UNIX_EPOCH).unwrap_or_default();\n"
                "                    (std::time::UNIX_EPOCH + d).into()\n"
                "                };"
            )
            if old_gpu in content:
                content = content.replace(old_gpu, new_gpu)
                gpu_rs.write_text(content, encoding="utf-8")
                print("[photocraft] Patched gpu.rs to safely convert web_time to chrono on wasm32")

def build_app(app_name, repo_path, fonts_dir=None, skip_build=False, commit_sha=None):
    # Patch known upstream bugs before compilation
    patch_upstream_sources(repo_path, app_name)

    # Inject commit SHA into Cargo.toml so WebAssembly About dialog renders commit version
    sha, new_ver = inject_commit_version(repo_path, commit_sha, app_name)

    env = os.environ.copy()
    env["CI"] = "true"
    # Allow larger WebAssembly binaries for Firebase Hosting (default Cloudflare limit is 24 MiB)
    app_upper = app_name.upper().replace('-', '_')
    env[f"{app_upper}_WASM_MAX_BYTES"] = "52428800"
    env[f"{app_upper}_WEB_MAX_FILE_BYTES"] = "52428800"
    env[f"{app_upper}_MAX_FILE_BYTES"] = "52428800"
    env["FIGCRAFT_WASM_MAX_BYTES"] = "52428800"
    env["PHOTOCRAFT_WEB_MAX_FILE_BYTES"] = "52428800"
    env["TEXTURECRAFT_WEB_MAX_FILE_BYTES"] = "52428800"
    env["MATERIALCRAFT_WEB_MAX_FILE_BYTES"] = "52428800"
    env["MAX_FILE_BYTES"] = "52428800"

    # Reduce linker memory & build time on heavy WASM apps that otherwise OOM/timeout on 16GB runners
    if app_name in ("fieldcraft", "solidcraft", "vectorcraft"):
        env["CARGO_PROFILE_RELEASE_DEBUG"] = "0"
        env["CARGO_PROFILE_RELEASE_STRIP"] = "debuginfo"
        env["CARGO_PROFILE_RELEASE_LTO"] = "false"
        env["CARGO_PROFILE_RELEASE_OPT_LEVEL"] = "2"
        env["CARGO_BUILD_JOBS"] = "2"
        env["CARGO_INCREMENTAL"] = "0"
        for idx_html in repo_path.glob("apps/*/index.html"):
            idx_text = idx_html.read_text(encoding="utf-8")
            new_idx = re.sub(r'\sdata-wasm-opt(?:-[a-z-]+)?="[^"]*"', '', idx_text)
            if new_idx != idx_text:
                idx_html.write_text(new_idx, encoding="utf-8")
                print(f"[{app_name}] Stripped data-wasm-opt in {idx_html.relative_to(repo_path)} to avoid runner OOM/timeout")

    # Bake commit SHA provenance into environment variables
    if sha:
        env[f"{app_upper}_BUILD_SHA"] = sha
        env[f"{app_upper}_BUILD_DATE"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        if new_ver:
            env[f"{app_upper}_VERSION"] = new_ver
        env["BUILD_SHA"] = sha
        env["GIT_SHA"] = sha

    font_ref, needs_web_fonts = APP_FONTS.get(app_name, ('', False))
    dyn_ref, dyn_web = detect_upstream_fonts_config(repo_path, app_name)
    if dyn_ref is not None:
        font_ref = dyn_ref
        needs_web_fonts = dyn_web

    if fonts_dir and Path(fonts_dir).exists():
        fdir = str(Path(fonts_dir).resolve())
        env["CRAFT_FONTS_DIR"] = fdir
        env["PHOTOCRAFT_WEB_FONTS_DIR"] = fdir
        if needs_web_fonts:
            env["CRAFT_FONTS_REQUIRED"] = "1"
    elif "CRAFT_FONTS_DIR" in os.environ:
        fdir = os.environ["CRAFT_FONTS_DIR"]
        env["CRAFT_FONTS_DIR"] = fdir
        env["PHOTOCRAFT_WEB_FONTS_DIR"] = fdir
        if needs_web_fonts:
            env["CRAFT_FONTS_REQUIRED"] = "1"

    # Setup craft-i18n if requested by repo
    i18n_rev_file = repo_path / "craft-i18n.rev"
    i18n_dir = repo_path.parent / "craft-i18n"
    if i18n_rev_file.exists() and i18n_dir.exists():
        env["CRAFT_I18N_DIR"] = str(i18n_dir.resolve())
        env["CRAFT_I18N_REQUIRED"] = "1"

    package_sh = repo_path / "packaging" / "web" / "package.sh"
    if app_name == "notecraft" and (repo_path / ".github" / "web-build" / "apply-web-diff.py").exists():
        # NoteCraft applies web patches before building apps/notecraft-web with Trunk
        for patch_step in [
            [sys.executable, ".github/web-build/apply-web-diff.py", ".", ".github/web-build/web.diff"],
            [sys.executable, ".github/web-build/apply-web-patches.py", ".", ".github/web-build/patches.yaml"],
        ]:
            res = subprocess.run(patch_step, cwd=str(repo_path), env=env)
            if res.returncode != 0:
                raise RuntimeError(f"[{app_name}] Web patch step failed: {' '.join(patch_step)}")
        web_dir = repo_path / "apps" / "notecraft-web"
        dist_target = repo_path / "dist" / "web"
        print(f"[{app_name}] Building web target using trunk in {web_dir}...")
        res = subprocess.run(["trunk", "build", "--release", "--public-url", "./", "--dist", str(dist_target)], cwd=str(web_dir), env=env)
        if res.returncode != 0:
            raise RuntimeError(f"[{app_name}] Trunk build failed with exit code {res.returncode}")
    elif package_sh.exists():
        # Upstream bugfix:
        # 1. Ensure wasm-bindgen snippets (eframe inline JS) are bundled into package zip
        # 2. Trunk 0.22.2+ can hash .js and _bg.wasm independently, so fall back to any *.js in $APP
        try:
            sh_content = package_sh.read_text(encoding="utf-8")
            changed = False
            if 'GLUE="$APP/$STEM.js"' in sh_content and 'find "$APP" -maxdepth 1' not in sh_content:
                sh_content = sh_content.replace(
                    'GLUE="$APP/$STEM.js"',
                    'GLUE="$APP/$STEM.js"\nif [[ ! -f "$GLUE" ]]; then GLUE="$(find "$APP" -maxdepth 1 -name \'*.js\' | head -n 1)"; fi'
                )
                changed = True
            if 'cp "$GLUE"' in sh_content and 'APP/snippets' not in sh_content:
                snippet_patch = '''cp "$GLUE" "$WORK/$NAME/app/photocraft-web.js"
if [[ -d "$APP/snippets" ]]; then
  cp -R "$APP/snippets" "$WORK/$NAME/app/"
  cp -R "$APP/snippets" "$WORK/$NAME/"
fi
if [[ -d "$BOOT/snippets" ]]; then
  cp -R "$BOOT/snippets" "$WORK/$NAME/"
fi'''
                sh_content = sh_content.replace('cp "$GLUE" "$WORK/$NAME/app/photocraft-web.js"', snippet_patch)
                changed = True
            if changed:
                package_sh.write_text(sh_content, encoding="utf-8")
                print(f"[{app_name}] Patched package.sh for Trunk 0.22.2+ glue & wasm-bindgen snippets")
        except Exception as e:
            print(f"[{app_name}] Notice: package.sh patch check: {e}")

        cmd = ["bash", "packaging/web/package.sh"]
        if skip_build:
            cmd.append("--skip-build")
        print(f"[{app_name}] Executing: {' '.join(cmd)}")
        result = subprocess.run(cmd, cwd=str(repo_path), env=env)
        if result.returncode != 0:
            raise RuntimeError(f"[{app_name}] Web build failed with exit code {result.returncode}")
    else:
        # Fallback for apps building directly with Trunk (e.g. fieldcraft)
        web_dir = repo_path / "apps" / f"{app_name}-web"
        if not web_dir.exists():
            web_dir = repo_path / "apps" / "web"
        if not web_dir.exists():
            candidates = [p.parent for p in repo_path.glob("**/index.html") if "dist" not in p.parts and "target" not in p.parts]
            if candidates:
                web_dir = candidates[0]
            else:
                raise FileNotFoundError(f"[{app_name}] Missing packaging script or web app directory in {repo_path}")

        print(f"[{app_name}] Building web target using trunk in {web_dir}...")
        dist_target = repo_path / "dist" / "web"
        trunk_cmd = ["trunk", "build", "--release", "--public-url", "./", "--dist", str(dist_target)]
        result = subprocess.run(trunk_cmd, cwd=str(web_dir), env=env)
        if result.returncode != 0:
            raise RuntimeError(f"[{app_name}] Trunk build failed with exit code {result.returncode}")

def extract_and_install(app_name, repo_path, output_dir):
    out_path = Path(output_dir).resolve()
    clean_dir(out_path)

    # 1. Look for release zip in dist/release/*.zip or dist/*.zip
    zip_candidates = list((repo_path / "dist" / "release").glob("*.zip"))
    if not zip_candidates:
        zip_candidates = list((repo_path / "dist").glob("*.zip"))

    if zip_candidates:
        zip_file = zip_candidates[0]
        print(f"[{app_name}] Extracting packaged release artifact: {zip_file.name}")
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            with zipfile.ZipFile(zip_file, "r") as z:
                z.extractall(tmp_path)
            src_root = find_extracted_root(tmp_path)
            for item in src_root.iterdir():
                dst = out_path / item.name
                if item.is_dir():
                    shutil.copytree(item, dst)
                else:
                    shutil.copy2(item, dst)
    elif (repo_path / "target" / "web-package").exists():
        # 2. Look for web-package directory
        web_package = repo_path / "target" / "web-package"
        pkg_dirs = [p for p in web_package.iterdir() if p.is_dir()]
        if pkg_dirs:
            src_root = pkg_dirs[0]
            print(f"[{app_name}] Copying from web-package directory: {src_root.name}")
            for item in src_root.iterdir():
                dst = out_path / item.name
                if item.is_dir():
                    shutil.copytree(item, dst)
                else:
                    shutil.copy2(item, dst)
        else:
            raise FileNotFoundError(f"[{app_name}] No output directory found inside {web_package}")
    elif (repo_path / "dist" / "web" / "index.html").exists():
        # 3. Look for dist/web directory from Trunk
        src_root = repo_path / "dist" / "web"
        print(f"[{app_name}] Copying from dist/web directory: {src_root}")
        for item in src_root.iterdir():
            dst = out_path / item.name
            if item.is_dir():
                shutil.copytree(item, dst)
            else:
                shutil.copy2(item, dst)
    elif (repo_path / "apps" / f"{app_name}-web" / "dist" / "index.html").exists():
        # 4. Look for apps/<app>-web/dist directory
        src_root = repo_path / "apps" / f"{app_name}-web" / "dist"
        print(f"[{app_name}] Copying from apps/{app_name}-web/dist: {src_root}")
        for item in src_root.iterdir():
            dst = out_path / item.name
            if item.is_dir():
                shutil.copytree(item, dst)
            else:
                shutil.copy2(item, dst)
    else:
        raise FileNotFoundError(f"[{app_name}] Could not find built release zip, web-package, or dist/web directory")

    # 5. Restore wasm-bindgen snippets if omitted by upstream package script
    snippet_candidates = [
        repo_path / "dist" / "web" / "snippets",
        repo_path / "apps" / f"{app_name}-web" / "dist" / "snippets",
        repo_path / "dist" / "snippets"
    ]
    for cdir in [repo_path / "dist", repo_path / "target"]:
        if cdir.exists():
            for s in cdir.rglob("snippets"):
                if s.is_dir() and any(s.glob("**/*.js")):
                    snippet_candidates.append(s)

    for snip in snippet_candidates:
        if snip.exists() and snip.is_dir():
            if (out_path / "app").exists():
                app_dst = out_path / "app" / "snippets"
                if not app_dst.exists():
                    print(f"[{app_name}] Restoring missing snippets to {app_dst}")
                    shutil.copytree(snip, app_dst)
            root_dst = out_path / "snippets"
            if not root_dst.exists():
                print(f"[{app_name}] Restoring missing snippets to {root_dst}")
                shutil.copytree(snip, root_dst)
            break

    # Patch index.html with canonical & domain routing
    patch_index_html(out_path, app_name)

    # 6. Fallback favicon.ico if missing
    favicon_path = out_path / "favicon.ico"
    if not favicon_path.exists():
        icon_svg = ROOT_DIR / "icons" / f"{app_name}.svg"
        if icon_svg.exists():
            shutil.copy2(icon_svg, favicon_path)
            print(f"[{app_name}] Created fallback favicon.ico from {icon_svg.name}")

    # 7. Fallback fonts/manifest.txt if missing
    fonts_dir = out_path / "fonts"
    manifest_path = fonts_dir / "manifest.txt"
    if not manifest_path.exists():
        fonts_dir.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text("# No served fonts\n", encoding="utf-8")
        print(f"[{app_name}] Created fallback fonts/manifest.txt")

    print(f"[{app_name}] Successfully installed web application to {out_path}")

def main():
    parser = argparse.ArgumentParser(description="Build Upstream CraftApp from Main Branch")
    parser.add_argument("--app", required=True, help="Application name (e.g. photocraft, cadcraft)")
    parser.add_argument("--repo-dir", help="Path to checked out upstream repository")
    parser.add_argument("--branch", default="main", help="Upstream branch to checkout (if cloning)")
    parser.add_argument("--output-dir", help="Target output directory for built web assets")
    parser.add_argument("--fonts-dir", help="Path to craft-fonts directory (if needed)")
    parser.add_argument("--commit-sha", help="Commit SHA of upstream main to bake into version/About dialog")
    parser.add_argument("--skip-build", action="store_true", help="Skip compilation and package existing build")

    args = parser.parse_args()
    app_name = args.app.lower()

    if args.output_dir:
        output_dir = Path(args.output_dir).resolve()
    else:
        output_dir = ROOT_DIR / "dist" / app_name

    cleanup_repo = False
    if args.repo_dir:
        repo_path = Path(args.repo_dir).resolve()
    else:
        temp_dir = tempfile.mkdtemp(prefix=f"craftapp-{app_name}-")
        repo_path = Path(temp_dir)
        cleanup_repo = True
        repo_slug = APP_REPOS.get(app_name, f"storytold/{app_name}")
        upstream_url = f"https://github.com/{repo_slug}.git"
        clone_repo(upstream_url, repo_path, branch=args.branch)

    try:
        build_app(app_name, repo_path, fonts_dir=args.fonts_dir, skip_build=args.skip_build, commit_sha=args.commit_sha)
        extract_and_install(app_name, repo_path, output_dir)
    finally:
        if cleanup_repo and repo_path.exists():
            shutil.rmtree(repo_path, ignore_errors=True)

if __name__ == "__main__":
    main()

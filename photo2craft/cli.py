"""Photo analysis and an offline build path, without a web application."""
import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path

from .model import parse_plan_json
from .pipeline import compile_document
from .render import write_comparison
from .trellis import DEFAULT_RESOLUTION, RESOLUTIONS


def save_json(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def build(plan_path: Path, out: Path, photo: Path | None, extent: int):
    original = parse_plan_json(plan_path.read_text(encoding="utf-8"))
    plan, result, resolution = compile_document(original, extent)
    out.mkdir(parents=True, exist_ok=True)
    if resolution is not None:
        save_json(out / 'resolved-plan.json', plan.model_dump(mode='json'))
        save_json(out / 'spatial-resolution.json', resolution)
    save_json(out / "blocks.json", result.as_dict())
    save_json(out / "summary.json", {
        "block_count": len(result.blocks),
        "size": [max(p[i] for p in result.blocks)+1 for i in range(3)],
        "warnings": result.warnings,
        "note": "Structural diagnostics, not photo similarity scores.",
    })
    write_comparison(result, photo, out / "comparison.png", plan.view)
    save_json(out / "build.json", {
        "extent": extent,
        "plan_sha256": hashlib.sha256(plan_path.read_bytes()).hexdigest(),
        "photo_sha256": hashlib.sha256(photo.read_bytes()).hexdigest() if photo else None,
        "source_sha256": {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                          for name in ("model.py", "compile.py", "pipeline.py", "render.py") + (("spatial.py",) if resolution is not None else ())},
        "dependencies": {name: importlib.metadata.version(name) for name in ("Pillow", "pydantic")},
    })
    print(f"Built {len(result.blocks)} blocks; {len(result.warnings)} warnings. Output: {out}")


def main():
    parser = argparse.ArgumentParser(description="Photo2Craft generation experiment")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="compile a saved plan without an API key")
    b.add_argument("plan", type=Path)
    b.add_argument("--photo", type=Path)
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--extent", type=int, default=48)
    a = sub.add_parser("analyze", help="send one photo to Gemini, then compile the returned plan")
    a.add_argument("photo", type=Path)
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("--model", default="gemini-3.5-flash-lite")
    a.add_argument("--requirements", default="")
    a.add_argument("--extent", type=int, default=48)
    t = sub.add_parser('attach', help='experimental additions to an immutable v1 plan')
    t.add_argument('baseline', type=Path)
    t.add_argument('--photo', type=Path, required=True)
    t.add_argument('--out', type=Path, required=True)
    t.add_argument('--model', default='gemini-3.5-flash-lite')
    t.add_argument('--extent', type=int, default=48)
    r = sub.add_parser("replay", help="validate a saved API response and build it without another API call")
    r.add_argument("response", type=Path)
    r.add_argument("--photo", type=Path)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--extent", type=int, default=48)
    r.add_argument('--baseline', type=Path, help='v1 baseline for replaying an attachment proposal response')
    s = sub.add_parser('serve', help='open the local 3D example viewer without an API key')
    s.add_argument('--port', type=int, default=8000)
    s.add_argument('--examples', type=Path, default=Path('examples'))
    s.add_argument('--mesh-result', type=Path, help='add the output directory from voxelize to the viewer')
    java = sub.add_parser('export-java', help='export saved blocks to Minecraft Java 26.3 NBT and a data-pack ZIP')
    java.add_argument('blocks', type=Path)
    java.add_argument('--out', type=Path, required=True)
    java.add_argument('--name', default='building')
    edges = sub.add_parser('review-edges', help='find and repair selected straight-line gaps in a saved GLB result')
    edges.add_argument('directory', type=Path)
    edges.add_argument('--mesh', required=True, type=Path, help='the GLB used in the saved result')
    edges.add_argument('--out', required=True, type=Path)
    edges.add_argument('--select', type=int, nargs='+', default=(), help='apply these candidate numbers')
    edges.add_argument('--from-scan', type=Path, help='edge-candidates.json from the same reviewed input')
    edges.add_argument('--view', type=int, choices=range(8), action='append', help='Clay comparison view, repeatable')
    v = sub.add_parser('voxelize', help='turn a GLB into blocks and compare with optional Clay views')
    v.add_argument('mesh', type=Path)
    v.add_argument('--out', type=Path, required=True)
    v.add_argument('--photo', type=Path)
    v.add_argument('--clay', type=Path)
    v.add_argument('--extent', type=int, default=48)
    v.add_argument('--front-yaw', type=float, default=0)
    v.add_argument('--straighten-posts', action='store_true', help='thin repeated near-vertical mesh posts')
    prepare = sub.add_parser('prepare-mesh-review', help='save the block draft and Clay review panels')
    prepare.add_argument('mesh', type=Path)
    prepare.add_argument('--photo', required=True, type=Path)
    prepare.add_argument('--clay', required=True, type=Path)
    prepare.add_argument('--out', required=True, type=Path)
    prepare.add_argument('--extent', type=int, default=48)
    prepare.add_argument('--front-yaw', type=float, default=0)
    finish = sub.add_parser('finish-mesh-review', help='apply Gemini review and save a final block result')
    finish.add_argument('directory', type=Path)
    finish.add_argument('--response', type=Path, help='replay a saved Gemini REST response offline')
    finish.add_argument('--windows', action='store_true', help='also transfer visible windows from the source photo')
    finish.add_argument('--photo-layout', action='store_true', help='use photo-led materials and straight wall-grid windows')
    finish.add_argument('--photo-clay', action='store_true', help='match whole photo window outlines to visible Clay wall faces')
    finish.add_argument('--facade-review', action='store_true', help='review glazed windows and open space with both photo and Clay')
    finish.add_argument('--straighten-posts', action='store_true', help='thin repeated near-vertical mesh posts')
    finish.add_argument('--window-view', type=int, choices=range(8), action='append',
                        help='restrict window alignment to a given Clay view, repeatable')
    m = sub.add_parser('generate-mesh', help='generate a GLB and Clay views with TRELLIS.2 ZeroGPU')
    m.add_argument('photo', type=Path)
    m.add_argument('--out', type=Path, required=True)
    m.add_argument('--token-config', type=Path, help='read aliases from an existing Hugging Face token config')
    m.add_argument('--resolution', choices=RESOLUTIONS, default=DEFAULT_RESOLUTION)
    auth = sub.add_parser('trellis-auth', help='save Hugging Face tokens in a local file')
    auth.add_argument('--list', dest='list_only', action='store_true', help='show how many tokens are saved')
    sub.add_parser('gemini-auth', help='save a free Gemini API key in the project local directory')
    args = parser.parse_args()
    try:
        if args.command == 'serve':
            from .server import serve
            serve(args.examples, args.port, mesh_result=args.mesh_result)
        elif args.command == 'export-java':
            from .java_export import export_java
            export_java(args.blocks, args.out, args.name)
        elif args.command == 'review-edges':
            from .edge_review import review_edges
            review_edges(args.directory, args.mesh, args.out, selected=args.select, views=args.view,
                         scan_path=args.from_scan)
        elif args.command == 'voxelize':
            try:
                from .mesh import write_review
                write_review(args.mesh, args.out, photo=args.photo, clay=args.clay,
                             extent=args.extent, front_yaw=args.front_yaw, regularize_posts=args.straighten_posts)
            except ImportError:
                raise ValueError('GLB 변환 의존성을 설치해 주세요 (pip install -e ".[mesh]").') from None
        elif args.command == 'generate-mesh':
            from .trellis import generate_mesh
            generate_mesh(args.photo, args.out, args.token_config, resolution=args.resolution)
        elif args.command in ('prepare-mesh-review', 'finish-mesh-review'):
            try:
                from .surface_review import finish_review, prepare_review
                if args.command == 'prepare-mesh-review':
                    prepare_review(args.mesh, args.out, photo=args.photo, clay=args.clay,
                                   extent=args.extent, front_yaw=args.front_yaw)
                elif args.photo_layout or args.photo_clay or args.facade_review:
                    from .photo_layout import finish_photo_layout
                    finish_photo_layout(args.directory, response_path=args.response, views=args.window_view,
                                        projected=args.photo_clay, facade=args.facade_review,
                                        regularize_posts=args.straighten_posts)
                else:
                    views = args.window_view or ([] if args.windows else None)
                    finish_review(args.directory, response_path=args.response, window_views=views,
                                  regularize_posts=args.straighten_posts)
            except ImportError:
                raise ValueError('GLB 변환 의존성을 설치해 주세요 (pip install -e ".[mesh]").') from None
        elif args.command == 'trellis-auth':
            from .trellis_auth import manage_tokens
            manage_tokens(list_only=args.list_only)
        elif args.command == 'gemini-auth':
            from .gemini_auth import save_review_key
            save_review_key()
        elif args.command == 'analyze':
            from .analyze import analyze
            plan = analyze(args.photo, args.out, args.model, args.requirements)
            build(plan, args.out, args.out/'input.jpg', args.extent)
        elif args.command == 'attach':
            from .analyze import analyze
            plan = analyze(args.photo, args.out, args.model, '', base_plan=args.baseline)
            build(plan, args.out, args.out/'input.jpg', args.extent)
        elif args.command == 'replay':
            from .analyze import read_plan
            if args.out.exists():
                raise ValueError('replay output directory already exists; choose a new directory')
            raw = args.response.read_bytes()
            if args.baseline is not None:
                from .model import Plan
                from .spatial import AttachmentProposal, OverlayPlan
                baseline = Plan.model_validate_json(args.baseline.read_text(encoding='utf-8'))
                proposal = read_plan(json.loads(raw), AttachmentProposal)
                plan = OverlayPlan(schema_version=3, baseline=baseline, additions=proposal)
                plan.spatial_plan()
            else:
                plan = read_plan(json.loads(raw))
            args.out.mkdir(parents=True)
            save_json(args.out/'plan.json', plan.model_dump(mode='json'))
            save_json(args.out/'replay.json', {
                'response_sha256': hashlib.sha256(raw).hexdigest(),
                'baseline_sha256': hashlib.sha256(args.baseline.read_bytes()).hexdigest() if args.baseline else None,
                'note': 'Unedited model response validated by the current parser; no API request or hand-edited plan.',
            })
            build(args.out/'plan.json', args.out, args.photo, args.extent)
        else:
            build(args.plan, args.out, args.photo, args.extent)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{type(exc).__name__}: {exc}\n")


if __name__ == "__main__":
    main()

"""Model-bound image normalization: the safe MIME set and the pixel/quality settings."""
from settings_registry import _section, setting

# ─── Model-bound image normalization (SYSTEM: thumbnails) ─────────────────────
# Images are normalized on the way to the model: pixel area capped + format
# restricted to the set the target model actually decodes. Measured against the
# live dev endpoint (nnp-llm-router), not vendor docs (source: the retired
# probe-vision.py — its method survives in git history).
# INVARIANT: WebP never reaches the model. Why: on both local Qwen3.6 models a
# WebP part is silently dropped (23 prompt tokens = text-only level) and the
# model hallucinates a confident wrong answer about an image it never saw. The
# output safe set is therefore {PNG, JPEG} regardless of source format.
MODEL_IMAGE_SAFE_MIMES = frozenset({"image/png", "image/jpeg"})
# WHY: cost is a pure function of pixel AREA, saturating flat at ~1.25 Mpx.
# Why: measured linear cost up to ~1.25 Mpx, then a flat ~1100-token ceiling
# independent of aspect ratio (2576x2576 and 1400x1400 both bill 1112). So we cap
# total pixels — scaling both sides by sqrt(cap/area) — never the long edge (that
# lets 3000x500 through at 1.5 Mpx while needlessly shrinking 1200x1200), and
# never upscale.
# What the cap buys: ~4x smaller payload/base64 (25.9KB -> 6.4KB at 2576x2576),
# lower latency, and a deterministic resize so the data-URI bytes are stable and
# the prompt cache can hit.
# What it does NOT buy — do not re-add this claim: better legibility. The server
# downscales to this same budget itself, so text too small to survive our LANCZOS
# was already lost. Measured on a rendered size label at 2576x2576: raw read back
# "257x1255", normalized read back "39578x5378" — both wrong, identical token
# cost. Small text in a full-page scan needs tiling/crops, not a different cap.
# Swapping the model behind the endpoint moves this number — re-measure against the
# endpoint (the retired probe-vision method: send images, compare billed tokens
# across pixel areas) and adjust here.
_section("models", "Images for the model")
MODEL_IMAGE_MAX_PIXELS = setting(
    "MODEL_IMAGE_MAX_PIXELS", int, default=1_250_000, min=10_000,
    label="Model image pixel cap",
    help="Total-pixel cap for images normalized on the way to the model "
         "(cost is a function of pixel area). Above ~1.3 Mpx a pressed PNG "
         "can exceed 4 MiB, past the size dsh forwards unchanged — it then "
         "re-encodes the image silently.",
)
MODEL_IMAGE_JPEG_QUALITY = setting(
    "MODEL_IMAGE_JPEG_QUALITY", int, default=85, min=1, max=100,
    label="Model image JPEG quality",
    help="JPEG quality for the model-bound image variant.",
)
# Which models accept image_url parts is NOT configured here: the gateway reports
# it per model, the DRIVER resolves it (plugin caps.ts), and the backend's vision
# gate reads the driver's reply (driver.client.agent_capability).

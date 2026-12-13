#!/bin/sh
# Encodes the demo film's frames (screenshots/film.spec.ts, in
# test-results/film) for the landing page and the README:
#   docs/images/deploy-demo.mp4         H.264, for every browser
#   docs/images/deploy-demo.gif         for the README (GitHub plays no video there)
#   docs/images/deploy-demo-poster.jpg  the first frame, until the video plays
# Needs ffmpeg (with libx264). No WebM: VP9 came out larger than H.264 for
# this screen recording. Run from ui/: `npm run film` runs
# the spec, then this.
set -eu

src=test-results/film/frames.txt
out=../docs/images/deploy-demo
[ -f "$src" ] || { echo "no $src: run the film spec first" >&2; exit 1; }

# the frames come when the page changes; resample to a constant rate
in="-hide_banner -loglevel error -y -f concat -safe 0 -i $src"

ffmpeg $in -an -vf "fps=25,format=yuv420p" \
  -c:v libx264 -preset veryslow -tune animation -crf 30 -movflags +faststart "$out.mp4"
ffmpeg $in -an -filter_complex \
  "fps=10,scale=900:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle" \
  "$out.gif"
ffmpeg $in -an -frames:v 1 -q:v 3 "$out-poster.jpg"

for f in "$out.mp4" "$out.gif" "$out-poster.jpg"; do
  printf '%s\t%s KB\n' "$f" "$(( $(wc -c < "$f") / 1024 ))"
done

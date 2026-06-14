import cv2
import os
import argparse

def extract_frames(video_path, output_dir, fps=2):
    os.makedirs(output_dir, exist_ok=True)
    cap = cv2.VideoCapture(video_path)
    video_fps = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    interval = max(1, int(video_fps / fps))
    idx = 0
    saved = 0
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if idx % interval == 0:
            out_path = os.path.join(output_dir, f"frame_{saved:06d}.png")
            cv2.imwrite(out_path, frame)
            saved += 1
        idx += 1
    cap.release()
    print(f"Extracted {saved} frames from {video_path} (video_fps={video_fps}, total={total_frames})")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--video_path", required=True)
    parser.add_argument("--output_dir", required=True)
    parser.add_argument("--fps", type=float, default=2)
    args = parser.parse_args()
    extract_frames(args.video_path, args.output_dir, args.fps)

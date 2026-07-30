import { useRef } from "react";

// Plays once on mount (page load/refresh). If it has already finished and
// the user hovers over it again, it replays from the start - same pattern
// as the hero mark on bodyformer.app. Framed as a rounded/shadowed "screen"
// rather than blended flush into the page background: the source video has
// its own light-gray gradient background that doesn't match the page's
// near-white background, so a deliberate frame reads better than an
// unintended color seam around the video.
export default function HeroVideo() {
  const videoRef = useRef<HTMLVideoElement>(null);

  function handleMouseEnter() {
    const video = videoRef.current;
    if (video && video.ended) {
      video.currentTime = 0;
      video.play();
    }
  }

  return (
    <video
      ref={videoRef}
      autoPlay
      muted
      playsInline
      onMouseEnter={handleMouseEnter}
      // Width-driven (not height-driven) sizing: the video's own aspect
      // ratio then determines its height automatically at any viewport
      // width, so it can never be letterboxed inside a taller/shorter
      // fixed box the way a fixed h-* class + max-w-full caused on
      // narrow screens.
      className="mx-auto mb-4 w-60 max-w-full rounded-2xl shadow-lg sm:w-72"
    >
      <source src="/hero-animation.mp4" type="video/mp4" />
    </video>
  );
}

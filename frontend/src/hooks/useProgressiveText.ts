import { useEffect, useRef, useState } from "react";

const REVEAL_INTERVAL_MS = 130;

export function useProgressiveText(fullText: string | null): {
  partial: string;
  done: boolean;
} {
  const [partial, setPartial] = useState("");
  const [done, setDone] = useState(true);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    if (timerRef.current) clearInterval(timerRef.current);

    if (!fullText) {
      setPartial("");
      setDone(true);
      return;
    }

    const words = fullText.split(" ");
    let count = 0;
    setDone(false);
    setPartial("");

    timerRef.current = setInterval(() => {
      count += 1;
      setPartial(words.slice(0, count).join(" "));
      if (count >= words.length) {
        setDone(true);
        if (timerRef.current) clearInterval(timerRef.current);
      }
    }, REVEAL_INTERVAL_MS);

    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [fullText]);

  return { partial, done };
}

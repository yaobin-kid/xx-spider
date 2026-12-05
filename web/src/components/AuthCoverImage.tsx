import { useEffect, useState } from "react";
import { fetchCoverBlobUrl } from "../api";

interface Props {
  movieId: number;
  alt: string;
}

export function AuthCoverImage({ movieId, alt }: Props) {
  const [src, setSrc] = useState<string>("");
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    let createdUrl = "";
    setFailed(false);
    setSrc("");

    fetchCoverBlobUrl(movieId)
      .then((url) => {
        if (!active) {
          URL.revokeObjectURL(url);
          return;
        }
        createdUrl = url;
        setSrc(url);
      })
      .catch(() => {
        if (active) setFailed(true);
      });

    return () => {
      active = false;
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [movieId]);

  if (failed || !src) {
    return <div className="cover-placeholder">{failed ? "暂无本地封面" : "加载封面..."}</div>;
  }

  return <img src={src} alt={alt} loading="lazy" />;
}

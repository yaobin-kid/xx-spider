import { useEffect, useState } from "react";
import { fetchGalleryBlobUrl } from "../api";

interface Props {
  movieId: number;
  index: number;
  alt: string;
  onClick?: () => void;
}

/** 详情剧照缩略图：走带登录令牌的接口取图，避免 <img src> 无法带 Authorization。 */
export function AuthGalleryImage({ movieId, index, alt, onClick }: Props) {
  const [src, setSrc] = useState<string>("");
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    let createdUrl = "";
    setFailed(false);
    setSrc("");

    fetchGalleryBlobUrl(movieId, index)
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
  }, [movieId, index]);

  if (failed) {
    return <div className="gallery-placeholder">剧照加载失败</div>;
  }
  if (!src) {
    return <div className="gallery-placeholder">加载中...</div>;
  }
  return <img src={src} alt={alt} loading="lazy" onClick={onClick} />;
}

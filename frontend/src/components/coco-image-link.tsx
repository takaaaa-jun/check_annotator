export function CocoImageLink({ imageId, className, children }: {
  imageId: number;
  className: string;
  children: string;
}) {
  return (
    <a
      href={`/coco-annotator/?image=${imageId}#/annotate/${imageId}`}
      target="coco-annotator"
      rel="opener"
      aria-label={`画像${imageId}をCOCO Annotatorで編集（COCO Annotatorのタブを再利用）`}
      className={className}
    >
      {children}
    </a>
  );
}

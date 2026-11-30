import QtQuick
import qs

// The wallpaper picker as a bento: the selected wallpaper large in the middle
// of the left, the next three in tiles of different sizes to its right and the
// two before it stacked at the edge. Stepping slides every wallpaper into its
// new place, growing, shrinking and changing corners on the way.
//
// The geometry lives in BentoLayout so the GIF tab can use the same bento with
// its own media. See that file for the four columns.
BentoLayout {
    id: root
}

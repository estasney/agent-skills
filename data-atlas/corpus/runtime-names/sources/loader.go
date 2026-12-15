package loader

import "fmt"

func target(region, day string) string {
	return fmt.Sprintf("events_%s_%s", region, day)
}

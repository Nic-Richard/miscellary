import { router } from 'expo-router';
import { Pressable, Text, View } from 'react-native';
import Svg, { Path } from 'react-native-svg';
import type { VoteKind, VoteState } from '@miscellary/shared';
import { useAuth } from '@/lib/auth';
import { useSync } from '@/lib/sync';
import { createThemedStyles, fonts, useColors } from '@/lib/theme';

export default function VoteControl({
  kind,
  item,
  label,
  compact = false,
}: {
  kind: VoteKind;
  item: { id: string } & VoteState;
  label: string;
  compact?: boolean;
}) {
  const colors = useColors();
  const styles = useStyles();
  const { user } = useAuth();
  const sync = useSync();
  const state = sync.vote(kind, item);

  function cast(value: 1 | -1) {
    if (!user) {
      router.push('/login');
      return;
    }
    sync.castVote(kind, item, state.my_vote === value ? 0 : value);
  }

  const arrow = (value: 1 | -1) => {
    const on = state.my_vote === value;
    return (
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={value === 1 ? 'Upvote' : 'Downvote'}
        accessibilityState={{ selected: on }}
        hitSlop={6}
        onPress={() => cast(value)}
        style={({ pressed }) => [
          styles.arrow,
          compact && styles.arrowCompact,
          on && styles.arrowOn,
          pressed && { opacity: 0.7 },
        ]}
      >
        <Svg width={compact ? 16 : 19} height={compact ? 16 : 19} viewBox="0 0 24 24">
          <Path
            d={value === 1 ? 'M12 4 4 14h5v6h6v-6h5Z' : 'M12 20 4 10h5V4h6v6h5Z'}
            fill={on ? colors.accentInk : colors.faint}
          />
        </Svg>
      </Pressable>
    );
  };

  return (
    <View
      accessibilityLabel={`${state.score} votes for ${label}`}
      style={compact ? styles.row : styles.column}
    >
      {arrow(1)}
      <Text style={[styles.score, compact && styles.scoreCompact]}>{state.score}</Text>
      {arrow(-1)}
    </View>
  );
}

const useStyles = createThemedStyles((colors) => ({
  column: { alignItems: 'center', gap: 2 },
  row: { flexDirection: 'row', alignItems: 'center' },
  arrow: { width: 36, height: 32, borderRadius: 8, alignItems: 'center', justifyContent: 'center' },
  arrowCompact: { width: 30, height: 30 },
  arrowOn: { backgroundColor: colors.sur2 },
  score: {
    color: colors.text,
    fontFamily: fonts.medium,
    fontSize: 17,
    minWidth: 20,
    textAlign: 'center',
  },
  scoreCompact: { fontSize: 15 },
}));
